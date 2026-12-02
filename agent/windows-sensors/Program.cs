using System.Text;
using System.Text.Json;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;
using LibreHardwareMonitor.Hardware;
using LibreHardwareMonitor.Hardware.Gpu;
using LibreHardwareMonitor.PawnIo;

Console.OutputEncoding = new UTF8Encoding(false);
Computer computer = new() { IsCpuEnabled = true, IsGpuEnabled = true };
string driver = SensorDriver.Probe();
try
{
    computer.Open();
    do
    {
        var readings = new List<Reading>();
        var failed = new List<string>();
        foreach (IHardware device in computer.Hardware)
        {
            try
            {
                device.Update();
                if (ReadDevice(device) is { } reading)
                    readings.Add(reading);
            }
            catch (Exception error)
            {
                failed.Add(device.HardwareType.ToString());
                Console.Error.WriteLine($"{device.Name}: {error.Message}");
            }
        }
        Console.WriteLine(JsonSerializer.Serialize(new { Readings = readings, PawnIo = driver, Failed = failed }));
        if (args.Contains("--once"))
            break;
        Thread.Sleep(TimeSpan.FromSeconds(1));
    } while (true);
}
catch (IOException)
{
    // The parent closed the pipe.
}
finally
{
    computer.Close();
}

static Reading? ReadDevice(IHardware device)
{
    string? kind = device.HardwareType switch
    {
        HardwareType.Cpu => "cpu",
        HardwareType.GpuNvidia => "NVIDIA",
        HardwareType.GpuAmd => "AMD",
        HardwareType.GpuIntel => "Intel",
        _ => null
    };
    if (kind is null)
        return null;

    ISensor[] sensors = device.Sensors;
    if (kind == "cpu")
    {
        float? watts = Pick(sensors, SensorType.Power, "CPU Package", "Package");
        var temperature = CpuTemperature(sensors);
        return new Reading(kind, device.Name, null,
            temperature.Value, null, watts > 0 ? watts : null, null, temperature.Source);
    }

    return new Reading(kind, device.Name, (device as GenericGpu)?.DeviceId,
        Pick(sensors, SensorType.Temperature, "GPU Core"),
        Pick(sensors, SensorType.Clock, "GPU Core"),
        Pick(sensors, SensorType.Power, "GPU Total", "GPU Board", "GPU Package", "GPU PPT", "GPU Power"),
        Pick(sensors, SensorType.Load, "GPU Core"), null);
}

static (float? Value, string? Source) CpuTemperature(ISensor[] sensors)
{
    (float? Value, string? Source) invalid = (null, null);
    foreach (string name in new[] { "CPU Package", "Core (Tdie)", "CPU (Tdie)", "Core (Tctl/Tdie)", "CPU (Tctl/Tdie)", "Core Max" })
    {
        if (Pick(sensors, SensorType.Temperature, name) is not float value)
            continue;
        if (value is > 0 and <= 150)
            return (value, name);
        invalid = (value, name);
    }
    return invalid;
}

static float? Pick(ISensor[] sensors, SensorType type, params string[] names)
{
    foreach (string name in names)
    {
        foreach (ISensor sensor in sensors)
        {
            if (sensor.SensorType == type && sensor.Name == name && sensor.Value is float value && float.IsFinite(value))
                return value;
        }
    }
    return null;
}

record Reading(string Kind, string Name, string? Device, float? Temp, float? Mhz, float? Watts, float? Load, string? TempSource);

static class SensorDriver
{
    [DllImport("kernel32.dll", EntryPoint = "CreateFileW", CharSet = CharSet.Unicode, SetLastError = true, ExactSpelling = true)]
    private static extern SafeFileHandle Open(string path, uint access, uint share, nint security, uint mode, uint flags, nint template);

    public static string Probe()
    {
        using var handle = Open(@"\\?\GLOBALROOT\Device\PawnIO", 0xC0000000, 3, 0, 3, 0, 0);
        int error = Marshal.GetLastPInvokeError();
        if (!handle.IsInvalid)
            return "available";
        return error switch
        {
            5 => "access_denied",
            2 or 3 => PawnIo.IsInstalled ? "not_running" : "not_installed",
            _ => "unavailable"
        };
    }
}
