using System.Text.Json;

namespace PrintPilot.Agent;

public sealed class AgentConfig
{
    public string ServerUrl { get; set; } = "http://127.0.0.1:8000";
    public string ShopId { get; set; } = string.Empty;
    public string ShopName { get; set; } = string.Empty;
    public string AgentToken { get; set; } = string.Empty;
    /// <summary>
    /// "sumatra" for real Windows printing via SumatraPDF.exe, or "mock" for zero-hardware testing.
    /// </summary>
    public string PrintMode { get; set; } = "sumatra";
    public string SumatraPath { get; set; } = @"C:\Program Files\PrintPilot\SumatraPDF.exe";
    public string MockOutputDir { get; set; } = @"C:\ProgramData\PrintPilot\mock_printer_output";
    public int HeartbeatIntervalSeconds { get; set; } = 15;
    public int PollIntervalSeconds { get; set; } = 2;

    public static string DefaultConfigPath =>
        Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),
            "PrintPilot",
            "config.json");

    public static AgentConfig Load(string? customPath = null)
    {
        var localPath = Path.Combine(AppContext.BaseDirectory, "config.json");
        var path = customPath
            ?? (File.Exists(localPath) ? localPath : DefaultConfigPath);

        if (!File.Exists(path))
        {
            var cfg = new AgentConfig();
            cfg.ApplyEnvironmentOverrides();
            return cfg;
        }

        var json = File.ReadAllText(path);
        var loaded = JsonSerializer.Deserialize<AgentConfig>(json, new JsonSerializerOptions
        {
            PropertyNameCaseInsensitive = true
        }) ?? new AgentConfig();

        loaded.ApplyEnvironmentOverrides();
        return loaded;
    }

    public void Save(string? customPath = null)
    {
        var path = customPath ?? DefaultConfigPath;
        var dir = Path.GetDirectoryName(path);
        if (!string.IsNullOrWhiteSpace(dir))
        {
            Directory.CreateDirectory(dir);
        }

        var json = JsonSerializer.Serialize(this, new JsonSerializerOptions { WriteIndented = true });
        File.WriteAllText(path, json);
    }

    private void ApplyEnvironmentOverrides()
    {
        if (Environment.GetEnvironmentVariable("PRINTPILOT_SERVER_URL") is { Length: > 0 } server)
            ServerUrl = server.TrimEnd('/');
        if (Environment.GetEnvironmentVariable("PRINTPILOT_SHOP_ID") is { Length: > 0 } shopId)
            ShopId = shopId;
        if (Environment.GetEnvironmentVariable("PRINTPILOT_AGENT_TOKEN") is { Length: > 0 } token)
            AgentToken = token;
        if (Environment.GetEnvironmentVariable("PRINTPILOT_PRINT_MODE") is { Length: > 0 } mode)
            PrintMode = mode.ToLowerInvariant();
        if (Environment.GetEnvironmentVariable("PRINTPILOT_SUMATRA_PATH") is { Length: > 0 } sumatra)
            SumatraPath = sumatra;
    }
}
