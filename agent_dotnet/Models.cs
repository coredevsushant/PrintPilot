using System.Text.Json.Serialization;

namespace PrintPilot.Agent;

public sealed class PrinterHeartbeatItem
{
    [JsonPropertyName("printer_name")]
    public string PrinterName { get; set; } = string.Empty;

    [JsonPropertyName("display_name")]
    public string DisplayName { get; set; } = string.Empty;

    [JsonPropertyName("is_color")]
    public bool IsColor { get; set; }

    [JsonPropertyName("supports_duplex")]
    public bool SupportsDuplex { get; set; }

    [JsonPropertyName("paper_sizes")]
    public List<string> PaperSizes { get; set; } = new() { "A4" };

    [JsonPropertyName("is_online")]
    public bool IsOnline { get; set; } = true;

    [JsonPropertyName("queue_depth")]
    public int QueueDepth { get; set; }
}

public sealed class AgentHeartbeatRequest
{
    [JsonPropertyName("shop_id")]
    public string ShopId { get; set; } = string.Empty;

    [JsonPropertyName("printers")]
    public List<PrinterHeartbeatItem> Printers { get; set; } = new();
}

public sealed class AgentPairRequest
{
    [JsonPropertyName("pairing_code")]
    public string PairingCode { get; set; } = string.Empty;
}

public sealed class AgentPairResponse
{
    [JsonPropertyName("ok")]
    public bool Ok { get; set; }

    [JsonPropertyName("shop_id")]
    public string ShopId { get; set; } = string.Empty;

    [JsonPropertyName("shop_name")]
    public string ShopName { get; set; } = string.Empty;

    [JsonPropertyName("agent_token")]
    public string AgentToken { get; set; } = string.Empty;
}

public sealed class NextJobsResponse
{
    [JsonPropertyName("jobs")]
    public List<PrintJobDto> Jobs { get; set; } = new();
}

public sealed class PrintJobDto
{
    [JsonPropertyName("job_id")]
    public string JobId { get; set; } = string.Empty;

    [JsonPropertyName("session_id")]
    public string SessionId { get; set; } = string.Empty;

    [JsonPropertyName("shop_id")]
    public string ShopId { get; set; } = string.Empty;

    [JsonPropertyName("token_code")]
    public string TokenCode { get; set; } = string.Empty;

    [JsonPropertyName("file_id")]
    public string FileId { get; set; } = string.Empty;

    [JsonPropertyName("original_name")]
    public string OriginalName { get; set; } = string.Empty;

    [JsonPropertyName("printer_name")]
    public string PrinterName { get; set; } = string.Empty;

    [JsonPropertyName("color_mode")]
    public string ColorMode { get; set; } = "bw";

    [JsonPropertyName("copies")]
    public int Copies { get; set; } = 1;

    [JsonPropertyName("duplex")]
    public int Duplex { get; set; }

    [JsonPropertyName("rotation_deg")]
    public int RotationDeg { get; set; }

    [JsonPropertyName("selected_pages")]
    public string SelectedPages { get; set; } = "ALL";
}

public sealed class AgentJobStatusRequest
{
    [JsonPropertyName("status")]
    public string Status { get; set; } = string.Empty;

    [JsonPropertyName("output_path")]
    public string? OutputPath { get; set; }
}
