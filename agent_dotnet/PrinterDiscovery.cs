using System.Drawing.Printing;
using System.Management;
using System.Runtime.Versioning;

namespace PrintPilot.Agent;

[SupportedOSPlatform("windows")]
public static class PrinterDiscovery
{
    private static readonly string[] VirtualPrinterKeywords =
    {
        "microsoft print to pdf",
        "microsoft xps document writer",
        "onenote",
        "fax",
        "anydesk",
        "adobe pdf",
        "foxit",
        "cutepdf",
    };

    public static List<PrinterHeartbeatItem> DiscoverPrinters(string printMode, ILogger logger)
    {
        if (string.Equals(printMode, "mock", StringComparison.OrdinalIgnoreCase))
        {
            return GetMockPrinters();
        }

        var wmiStats = ReadWmiPrinterStats(logger);
        var results = new List<PrinterHeartbeatItem>();

        foreach (string printerName in PrinterSettings.InstalledPrinters)
        {
            if (IsIgnoredVirtualPrinter(printerName))
            {
                continue;
            }

            try
            {
                var settings = new PrinterSettings { PrinterName = printerName };
                if (!settings.IsValid)
                {
                    continue;
                }

                // Dual-queue convention: if shopkeeper created "<Printer>_BW" locked to Grayscale,
                // force IsColor = false so the backend never sends color jobs to it.
                bool isColor = settings.SupportsColor;
                if (printerName.EndsWith("_BW", StringComparison.OrdinalIgnoreCase) ||
                    printerName.Contains(" B&W", StringComparison.OrdinalIgnoreCase) ||
                    printerName.Contains("(BW)", StringComparison.OrdinalIgnoreCase))
                {
                    isColor = false;
                }

                var paperSizes = new List<string>();
                foreach (PaperSize size in settings.PaperSizes)
                {
                    var name = size.PaperName.Trim();
                    if ((name.Equals("A4", StringComparison.OrdinalIgnoreCase) ||
                         name.Equals("Legal", StringComparison.OrdinalIgnoreCase) ||
                         name.Equals("A3", StringComparison.OrdinalIgnoreCase)) &&
                        !paperSizes.Contains(name, StringComparer.OrdinalIgnoreCase))
                    {
                        paperSizes.Add(name);
                    }
                }

                if (paperSizes.Count == 0)
                {
                    paperSizes.Add("A4");
                }

                bool isOnline = true;
                int queueDepth = 0;
                if (wmiStats.TryGetValue(printerName, out var stat))
                {
                    isOnline = stat.IsOnline;
                    queueDepth = stat.QueueDepth;
                }

                results.Add(new PrinterHeartbeatItem
                {
                    PrinterName = printerName,
                    DisplayName = printerName,
                    IsColor = isColor,
                    SupportsDuplex = settings.CanDuplex,
                    PaperSizes = paperSizes,
                    IsOnline = isOnline,
                    QueueDepth = queueDepth,
                });
            }
            catch (Exception ex)
            {
                logger.LogWarning(ex, "Skipping unreadable printer: {PrinterName}", printerName);
            }
        }

        return results;
    }

    private static bool IsIgnoredVirtualPrinter(string name)
    {
        var lower = name.ToLowerInvariant();
        // Allow ClawPDF if developer is testing without physical hardware
        if (lower.Contains("clawpdf"))
        {
            return false;
        }
        return VirtualPrinterKeywords.Any(k => lower.Contains(k));
    }

    private static Dictionary<string, (bool IsOnline, int QueueDepth)> ReadWmiPrinterStats(ILogger logger)
    {
        var map = new Dictionary<string, (bool IsOnline, int QueueDepth)>(StringComparer.OrdinalIgnoreCase);
        try
        {
            using var searcher = new ManagementObjectSearcher(
                "SELECT Name, WorkOffline, PrinterStatus, JobCountSinceLastReset FROM Win32_Printer");
            using var collection = searcher.Get();
            foreach (ManagementBaseObject obj in collection)
            {
                var name = obj["Name"]?.ToString();
                if (string.IsNullOrWhiteSpace(name))
                {
                    continue;
                }

                bool workOffline = obj["WorkOffline"] is bool b && b;
                // PrinterStatus: 3 = Idle, 4 = Printing, 5 = Warmup, 7 = Offline
                ushort status = obj["PrinterStatus"] is ushort s ? s : (ushort)3;
                bool isOnline = !workOffline && status != 7;
                int queueDepth = ReadSpoolerQueueCount(name);

                map[name] = (isOnline, queueDepth);
            }
        }
        catch (Exception ex)
        {
            logger.LogWarning(ex, "WMI printer status check failed; assuming installed printers are online.");
        }

        return map;
    }

    private static int ReadSpoolerQueueCount(string printerName)
    {
        try
        {
            var escaped = printerName.Replace("\\", "\\\\").Replace("'", "\\'");
            using var jobSearcher = new ManagementObjectSearcher(
                $"SELECT JobId FROM Win32_PrintJob WHERE Name LIKE '{escaped},%'");
            using var jobs = jobSearcher.Get();
            return jobs.Count;
        }
        catch
        {
            return 0;
        }
    }

    private static List<PrinterHeartbeatItem> GetMockPrinters() => new()
    {
        new PrinterHeartbeatItem
        {
            PrinterName = "Mock_Canon_BW",
            DisplayName = "Canon imageRUNNER (B&W A4)",
            IsColor = false,
            SupportsDuplex = true,
            PaperSizes = new List<string> { "A4", "Legal", "A3" },
            IsOnline = true,
            QueueDepth = 0,
        },
        new PrinterHeartbeatItem
        {
            PrinterName = "Mock_Epson_Color",
            DisplayName = "Epson EcoTank (Color A4)",
            IsColor = true,
            SupportsDuplex = false,
            PaperSizes = new List<string> { "A4" },
            IsOnline = true,
            QueueDepth = 0,
        },
    };
}
