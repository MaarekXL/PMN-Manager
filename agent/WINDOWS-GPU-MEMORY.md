# Windows GPU memory telemetry

## Windows agent 1.3.3

Windows 1.3.3 already sends dedicated GPU memory in the format the firmware accepts. The agent combines the adapter-wide WDDM **Dedicated Usage** counter with DXGI's dedicated capacity and matches both to the GPU by LUID. The root-level `vram.used` and `vram.total` values use GiB. Keep a valid zero for usage and use `null` for unavailable measurements. See [Windows GPU sampling](windows_gpu.py) and [telemetry assembly](windows_stats.py).

On an integrated GPU, DXGI can report a small firmware-reserved region as dedicated memory. The firmware displays a ratio when both dedicated values are present. The separate `gpu.reclaimable_mib` field comes from Linux `i915` and drives the **Shared · reclaimable** label. [Microsoft's GPU memory accounting](https://devblogs.microsoft.com/directx/gpus-in-the-task-manager/)

## Optional shared memory display

For a future Windows shared-memory reading, add the PDH counter `\GPU Adapter Memory(*)\Shared Usage` alongside **Dedicated Usage**. Match it to the same adapter LUID, convert bytes to MiB and leave ambiguous instances unavailable. Compare the result with **Task Manager → Performance → GPU → Shared GPU memory** for the selected adapter. Use the adapter-wide counter for this reading. DXGI's `QueryVideoMemoryInfo` measures the calling process and its budget. [Microsoft's GPU memory accounting](https://devblogs.microsoft.com/directx/gpus-in-the-task-manager/) · [DXGI memory query](https://learn.microsoft.com/en-us/windows/win32/api/dxgi1_4/nf-dxgi1_4-idxgiadapter3-queryvideomemoryinfo)

Use a separate optional field such as `gpu.shared_used_mib` for the Windows value. A firmware change would be needed to display it as **Shared** with a single value and no percentage. Keep dedicated VRAM in `vram` and reserve `gpu.reclaimable_mib` for reclaimable Linux buffers.

Run these commands from the installed Windows agent directory to validate the existing payload and diagnostics.

```powershell
.\PMN-Agent.exe --installed --sample
.\PMN-Agent.exe --hardware-check
```
