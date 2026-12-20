using System.Net.Http.Json;
using PrintPilot.Agent;

// One-time CLI pairing mode (used by installer or manual setup):
//   PrintPilotAgent.exe --pair 123456 --server https://api.printpilot.in --mode sumatra
if (args.Any(a => a.Equals("--pair", StringComparison.OrdinalIgnoreCase)))
{
    return await RunPairingAsync(args);
}

var config = AgentConfig.Load();

var builder = Host.CreateApplicationBuilder(args);
builder.Services.AddWindowsService(options =>
{
    options.ServiceName = "PrintPilotAgent";
});
builder.Services.AddSingleton(config);
builder.Services.AddHttpClient("PrintPilotApi");
builder.Services.AddHostedService<PrintWorker>();

var host = builder.Build();
await host.RunAsync();
return 0;

static async Task<int> RunPairingAsync(string[] args)
{
    string GetArg(string flag, string fallback = "")
    {
        int idx = Array.FindIndex(args, a => a.Equals(flag, StringComparison.OrdinalIgnoreCase));
        return idx >= 0 && idx + 1 < args.Length ? args[idx + 1] : fallback;
    }

    var config = AgentConfig.Load();
    var code = GetArg("--pair");
    var server = GetArg("--server", config.ServerUrl).TrimEnd('/');
    var mode = GetArg("--mode", config.PrintMode).ToLowerInvariant();
    var sumatra = GetArg("--sumatra", config.SumatraPath);

    if (string.IsNullOrWhiteSpace(code))
    {
        Console.Write("Enter 6-digit PrintPilot Shop Pairing Code: ");
        code = Console.ReadLine()?.Trim() ?? string.Empty;
    }

    using var http = new HttpClient { BaseAddress = new Uri(server + "/"), Timeout = TimeSpan.FromSeconds(15) };
    var resp = await http.PostAsJsonAsync("api/agent/pair", new AgentPairRequest { PairingCode = code });
    if (!resp.IsSuccessStatusCode)
    {
        Console.Error.WriteLine($"Pairing failed ({(int)resp.StatusCode}): {await resp.Content.ReadAsStringAsync()}");
        return 1;
    }

    var paired = await resp.Content.ReadFromJsonAsync<AgentPairResponse>();
    if (paired is null || !paired.Ok)
    {
        Console.Error.WriteLine("Pairing failed: invalid server response.");
        return 1;
    }

    config.ServerUrl = server;
    config.ShopId = paired.ShopId;
    config.ShopName = paired.ShopName;
    config.AgentToken = paired.AgentToken;
    config.PrintMode = mode;
    config.SumatraPath = sumatra;
    config.Save();

    Console.WriteLine($"Paired successfully with {paired.ShopName} ({paired.ShopId})!");
    Console.WriteLine($"Saved config to: {AgentConfig.DefaultConfigPath}");
    return 0;
}
