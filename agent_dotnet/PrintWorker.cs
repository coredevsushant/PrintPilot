using System.Diagnostics;
using System.Net.Http.Json;
using System.Runtime.Versioning;

namespace PrintPilot.Agent;

[SupportedOSPlatform("windows")]
public sealed class PrintWorker : BackgroundService
{
    private readonly AgentConfig _config;
    private readonly HttpClient _http;
    private readonly ILogger<PrintWorker> _logger;

    public PrintWorker(AgentConfig config, IHttpClientFactory httpClientFactory, ILogger<PrintWorker> logger)
    {
        _config = config;
        _http = httpClientFactory.CreateClient("PrintPilotApi");
        _http.BaseAddress = new Uri(_config.ServerUrl.TrimEnd('/') + "/");
        _http.Timeout = TimeSpan.FromSeconds(30);
        if (!string.IsNullOrWhiteSpace(_config.AgentToken))
        {
            _http.DefaultRequestHeaders.Remove("X-Agent-Token");
            _http.DefaultRequestHeaders.Add("X-Agent-Token", _config.AgentToken);
        }

        _logger = logger;
    }

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        if (string.IsNullOrWhiteSpace(_config.ShopId))
        {
            _logger.LogError(
                "ShopId is empty. Run `PrintPilotAgent.exe --pair <6-digit-code> --server <url>` first.");
            return;
        }

        _logger.LogInformation(
            "PrintPilot .NET Agent started | Shop: {ShopId} | Mode: {Mode} | Server: {Server}",
            _config.ShopId, _config.PrintMode, _config.ServerUrl);

        var lastHeartbeat = DateTimeOffset.MinValue;
        int consecutiveFailures = 0;

        while (!stoppingToken.IsCancellationRequested)
        {
            try
            {
                var now = DateTimeOffset.UtcNow;
                if ((now - lastHeartbeat).TotalSeconds >= _config.HeartbeatIntervalSeconds)
                {
                    await SendHeartbeatAsync(stoppingToken);
                    lastHeartbeat = now;
                }

                await PollAndExecuteJobsAsync(stoppingToken);
                consecutiveFailures = 0;
            }
            catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested)
            {
                break;
            }
            catch (Exception ex)
            {
                consecutiveFailures++;
                var backoffSeconds = Math.Min(30, Math.Max(_config.PollIntervalSeconds, consecutiveFailures * 2));
                _logger.LogWarning(ex, "Loop warning (retry in {Delay}s)", backoffSeconds);
                await Task.Delay(TimeSpan.FromSeconds(backoffSeconds), stoppingToken);
                continue;
            }

            await Task.Delay(TimeSpan.FromSeconds(_config.PollIntervalSeconds), stoppingToken);
        }
    }

    private async Task SendHeartbeatAsync(CancellationToken ct)
    {
        var printers = PrinterDiscovery.DiscoverPrinters(_config.PrintMode, _logger);
        var payload = new AgentHeartbeatRequest
        {
            ShopId = _config.ShopId,
            Printers = printers,
        };

        using var resp = await _http.PostAsJsonAsync("api/agent/heartbeat", payload, ct);
        resp.EnsureSuccessStatusCode();
        _logger.LogDebug("Heartbeat sent ({Count} printers)", printers.Count);
    }

    private async Task PollAndExecuteJobsAsync(CancellationToken ct)
    {
        var next = await _http.GetFromJsonAsync<NextJobsResponse>(
            $"api/agent/jobs/next?shop_id={Uri.EscapeDataString(_config.ShopId)}", ct);

        if (next?.Jobs is null || next.Jobs.Count == 0)
        {
            return;
        }

        foreach (var job in next.Jobs)
        {
            await ExecuteSingleJobAsync(job, ct);
        }
    }

    private async Task ExecuteSingleJobAsync(PrintJobDto job, CancellationToken ct)
    {
        bool isDuplex = job.Duplex != 0;
        _logger.LogInformation(
            "[Job {JobId}] Token #{Token} | {File} -> {Printer} ({Color}, {Copies}x, {Side}, rot={Rot}, pages={Pages})",
            job.JobId, job.TokenCode, job.OriginalName, job.PrinterName,
            job.ColorMode.ToUpperInvariant(), job.Copies, isDuplex ? "Duplex" : "One-Side",
            job.RotationDeg, job.SelectedPages);

        await UpdateJobStatusAsync(job.JobId, "PRINTING", null, ct);

        var tempPdf = Path.Combine(Path.GetTempPath(), $"printpilot_{job.JobId}.pdf");
        try
        {
            // Server returns the already page-sliced and rotated ready-to-print PDF!
            using (var pdfResp = await _http.GetAsync($"api/agent/jobs/{job.JobId}/print-pdf", ct))
            {
                pdfResp.EnsureSuccessStatusCode();
                await using var fs = File.Create(tempPdf);
                await pdfResp.Content.CopyToAsync(fs, ct);
            }

            string outputLabel;
            if (string.Equals(_config.PrintMode, "sumatra", StringComparison.OrdinalIgnoreCase))
            {
                await PrintWithSumatraAsync(job, tempPdf, isDuplex, ct);
                outputLabel = $"Printed to {job.PrinterName} ({job.Copies}x)";
            }
            else
            {
                Directory.CreateDirectory(_config.MockOutputDir);
                var safeName = SanitizeFilename(Path.GetFileNameWithoutExtension(job.OriginalName));
                var modeTag = $"{job.ColorMode}_{(isDuplex ? "duplex" : "oneside")}_{job.Copies}x_rot{job.RotationDeg}";
                var outFile = Path.Combine(
                    _config.MockOutputDir,
                    $"Token_{job.TokenCode}_{SanitizeFilename(job.PrinterName)}_{safeName}_{modeTag}.pdf");
                File.Copy(tempPdf, outFile, overwrite: true);
                await Task.Delay(500, ct);
                outputLabel = outFile;
                _logger.LogInformation("[MOCK PRINTED] Saved to {OutFile}", outFile);
            }

            await UpdateJobStatusAsync(job.JobId, "COMPLETED", outputLabel, ct);
            _logger.LogInformation("[Job {JobId}] COMPLETED (Token #{Token})", job.JobId, job.TokenCode);
        }
        catch (Exception ex)
        {
            _logger.LogError(ex, "[Job {JobId}] FAILED", job.JobId);
            await UpdateJobStatusAsync(job.JobId, "FAILED", $"Error: {ex.Message}", ct);
        }
        finally
        {
            try
            {
                if (File.Exists(tempPdf))
                {
                    File.Delete(tempPdf);
                }
            }
            catch
            {
                // Ignore temp cleanup failure
            }
        }
    }

    private async Task PrintWithSumatraAsync(PrintJobDto job, string pdfPath, bool isDuplex, CancellationToken ct)
    {
        if (!File.Exists(_config.SumatraPath))
        {
            throw new FileNotFoundException($"SumatraPDF.exe not found at {_config.SumatraPath}");
        }

        var settings = new List<string>
        {
            "fit",
            $"{Math.Max(1, job.Copies)}x",
            string.Equals(job.ColorMode, "bw", StringComparison.OrdinalIgnoreCase) ? "monochrome" : "color",
            isDuplex ? "duplexlong" : "simplex",
        };

        var psi = new ProcessStartInfo
        {
            FileName = _config.SumatraPath,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardError = true,
        };
        psi.ArgumentList.Add("-print-to");
        psi.ArgumentList.Add(job.PrinterName);
        psi.ArgumentList.Add("-print-settings");
        psi.ArgumentList.Add(string.Join(",", settings));
        psi.ArgumentList.Add("-silent");
        psi.ArgumentList.Add(pdfPath);

        using var proc = Process.Start(psi)
            ?? throw new InvalidOperationException("Failed to launch SumatraPDF.exe");

        using var timeoutCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
        timeoutCts.CancelAfter(TimeSpan.FromSeconds(60));
        await proc.WaitForExitAsync(timeoutCts.Token);

        if (proc.ExitCode != 0)
        {
            var err = await proc.StandardError.ReadToEndAsync(ct);
            throw new InvalidOperationException($"SumatraPDF exited with code {proc.ExitCode}: {err}");
        }
    }

    private async Task UpdateJobStatusAsync(string jobId, string status, string? outputPath, CancellationToken ct)
    {
        var req = new AgentJobStatusRequest { Status = status, OutputPath = outputPath };
        using var resp = await _http.PostAsJsonAsync($"api/agent/jobs/{jobId}/status", req, ct);
        resp.EnsureSuccessStatusCode();
    }

    private static string SanitizeFilename(string input)
    {
        var invalid = Path.GetInvalidFileNameChars();
        return new string(input.Select(c => invalid.Contains(c) || c == ' ' ? '_' : c).ToArray());
    }
}
