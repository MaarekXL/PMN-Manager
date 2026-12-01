using System.Text;
using System.Text.Json;
using LibreHardwareMonitor.Hardware;
using LibreHardwareMonitor.Hardware.Gpu;

Console.OutputEncoding = new UTF8Encoding(false);
Computer computer = new() { IsCpuEnabled = true, IsGpuEnabled = true };
try
{
    computer.Open();
    do
    {
        var readings = new List<Reading>();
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
                Console.Error.WriteLine($"{device.Name}: {error.Message}");
            }
        }
        Console.WriteLine(JsonSerializer.Serialize(readings));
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
        return new Reading(kind, device.Name, null,
            Pick(sensors, SensorType.Temperature, "CPU Package", "Core (Tctl/Tdie)", "Core (Tdie)", "CPU (Tctl/Tdie)"),
            null, watts > 0 ? watts : null, null);
    }

    return new Reading(kind, device.Name, (device as GenericGpu)?.DeviceId,
        Pick(sensors, SensorType.Temperature, "GPU Core"),
        Pick(sensors, SensorType.Clock, "GPU Core"),
        Pick(sensors, SensorType.Power, "GPU Total", "GPU Board", "GPU Package", "GPU PPT", "GPU Power"),
        Pick(sensors, SensorType.Load, "GPU Core"));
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

record Reading(string Kind, string Name, string? Device, float? Temp, float? Mhz, float? Watts, float? Load);
