using System.Text;
using System.Text.Json;
using System.Runtime.InteropServices;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace PmnManager;

internal static class Program
{
    [STAThread]
    private static void Main(string[] args)
    {
        Console.InputEncoding = new UTF8Encoding(false);
        Console.OutputEncoding = new UTF8Encoding(false);
        if (args.Length == 0 || !Path.IsPathFullyQualified(args[0]) ||
            !File.Exists(Path.Combine(args[0], ".settings.html")))
            return;

        ApplicationConfiguration.Initialize();
        Application.Run(new SettingsWindow(args[0], args.Contains("--hidden")));
    }
}

internal sealed class SettingsWindow : Form
{
    private const string Page = "https://pmn-manager.local/.settings.html";
    private readonly WebView2 view = new() { Dock = DockStyle.Fill, DefaultBackgroundColor = Color.FromArgb(6, 10, 24) };
    private readonly string assets;
    private readonly bool hidden;
    private bool pageReady;
    private string? pendingPage;

    [DllImport("dwmapi.dll", ExactSpelling = true)]
    private static extern int DwmSetWindowAttribute(IntPtr window, int attribute, ref uint value, int size);

    internal SettingsWindow(string assets, bool hidden)
    {
        this.assets = assets;
        this.hidden = hidden;
        Text = "PMN Manager";
        Width = 1140;
        Height = 750;
        MinimumSize = new Size(630, 485);
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Color.FromArgb(6, 10, 24);
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        AutoScaleMode = AutoScaleMode.Dpi;
        if (hidden)
        {
            Opacity = 0;
            ShowInTaskbar = false;
        }
        Controls.Add(view);
        Shown += async (_, _) => await LoadPage();
    }

    protected override void OnHandleCreated(EventArgs args)
    {
        base.OnHandleCreated(args);
        if (SystemInformation.HighContrast)
            return;
        const int CaptionColor = 35, TextColor = 36;
        uint caption = 0x210E08; // COLORREF: #080e21
        uint text = 0xF3EFED;
        DwmSetWindowAttribute(Handle, CaptionColor, ref caption, sizeof(uint));
        DwmSetWindowAttribute(Handle, TextColor, ref text, sizeof(uint));
    }

    private async Task LoadPage()
    {
        _ = Task.Run(ReadCommands);
        try
        {
            string data = Path.Combine(Path.GetDirectoryName(assets)!, "webview-profile");
            var environment = await CoreWebView2Environment.CreateAsync(userDataFolder: data);
            await view.EnsureCoreWebView2Async(environment);
            CoreWebView2 browser = view.CoreWebView2;
            browser.Settings.AreDevToolsEnabled = false;
            browser.Settings.AreDefaultContextMenusEnabled = false;
            browser.Settings.IsStatusBarEnabled = false;
            browser.Settings.AreDefaultScriptDialogsEnabled = false;
            browser.SetVirtualHostNameToFolderMapping("pmn-manager.local", assets, CoreWebView2HostResourceAccessKind.DenyCors);
            browser.NavigationStarting += (_, eventArgs) => eventArgs.Cancel = !IsPage(eventArgs.Uri);
            browser.NewWindowRequested += (_, eventArgs) => eventArgs.Handled = true;
            browser.DownloadStarting += (_, eventArgs) => eventArgs.Cancel = true;
            browser.PermissionRequested += (_, eventArgs) =>
            {
                if (eventArgs.PermissionKind != CoreWebView2PermissionKind.ClipboardRead ||
                    !IsPage(eventArgs.Uri) || !eventArgs.IsUserInitiated)
                    eventArgs.State = CoreWebView2PermissionState.Deny;
            };
            browser.WebMessageReceived += (_, eventArgs) =>
            {
                string message = eventArgs.WebMessageAsJson;
                if (IsPage(eventArgs.Source) && message.Length <= 32768)
                    Console.WriteLine(message);
            };
            browser.NavigationCompleted += (_, eventArgs) =>
            {
                if (!eventArgs.IsSuccess)
                {
                    ReportFailure($"WebView2 navigation failed ({eventArgs.WebErrorStatus}).");
                    return;
                }
                pageReady = true;
                Console.WriteLine("{\"host\":\"ready\"}");
                if (pendingPage is string page)
                    browser.PostWebMessageAsJson(JsonSerializer.Serialize(new { page }));
            };
            browser.Navigate(Page);
        }
        catch (Exception exception)
        {
            ReportFailure(exception.Message);
        }
    }

    private static bool IsPage(string value) => string.Equals(value, Page, StringComparison.OrdinalIgnoreCase);

    private async Task ReadCommands()
    {
        try
        {
            while (await Console.In.ReadLineAsync() is string line)
            {
                if (line.Length <= 65536 && !IsDisposed)
                    BeginInvoke(() => HandleCommand(line));
            }
        }
        catch (Exception error) when (error is IOException or InvalidOperationException)
        {
        }
        finally
        {
            if (!IsDisposed && IsHandleCreated)
                try { BeginInvoke(Close); } catch (InvalidOperationException) { }
        }
    }

    private void HandleCommand(string line)
    {
        try
        {
            using var command = JsonDocument.Parse(line);
            JsonElement data = command.RootElement;
            if (data.TryGetProperty("host", out var action) && action.GetString() == "show")
            {
                pendingPage = data.GetProperty("page").GetString();
                if (!hidden)
                {
                    if (WindowState == FormWindowState.Minimized)
                        WindowState = FormWindowState.Normal;
                    Activate();
                }
                if (pageReady)
                    view.CoreWebView2.PostWebMessageAsJson(JsonSerializer.Serialize(new { page = pendingPage }));
            }
            else if (view.CoreWebView2 is not null && IsPage(view.Source?.AbsoluteUri ?? ""))
            {
                view.CoreWebView2.PostWebMessageAsJson(line);
            }
        }
        catch (Exception error) when (error is JsonException or InvalidOperationException or KeyNotFoundException)
        {
        }
    }

    private void ReportFailure(string detail)
    {
        Console.WriteLine(JsonSerializer.Serialize(new { host = "error", detail }));
        if (!hidden)
            MessageBox.Show(this, "The settings window could not open. Check that the Microsoft Edge WebView2 Runtime is installed.\n\n" + detail,
                "PMN Manager", MessageBoxButtons.OK, MessageBoxIcon.Error);
        Close();
    }
}
