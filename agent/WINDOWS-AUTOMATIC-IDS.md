# Automatic PC IDs for the Windows agent

Windows agent 1.3.0 supports automatic PC IDs. Versions through 1.2.0 use fixed IDs and JSON v1 over UDP port 42100. The Waveshare firmware used with the updated Debian agent also accepts signed reservations on that port. See the [Windows setup guide](README-Windows.md#automatic-pc-ids) for pairing and mode selection.

## Slot policy

| IDs | Use |
| --- | --- |
| PC0 | Fixed ID for the main Debian PC and the default selection on the LCD |
| PC1–PC7 | Automatic working slots for paired agents |
| PC8–PC15 | Fixed IDs for existing or explicitly configured agents |

The portal lists active sources, the selected PC, and PC0. PC0 stays with Debian while its fixed stream is active. Each enabled GPU that sends metrics needs one slot. Use the confirmed ID from the firmware reply and support the full 0–15 range for compatibility with fixed IDs and earlier firmware. The [reservation specification](TELEMETRY-LEASES.md) gives the allocation order.

The firmware retains a reservation while it receives samples and frees it after 10 seconds of silence. After a display reboot, it starts with an empty slot table and a new boot nonce. A returning GPU can reclaim its last saved automatic ID when free. Until a new acknowledgement arrives, Windows can show the last assigned ID as a historical value.

## Windows agent 1.3.0

- Add per-GPU `Fixed` and `Automatic` modes in the settings UI. Preserve existing fixed IDs when migrating `settings.json` or importing an older installation. Keep the existing UDP v1 path for fixed mode. Let users choose between automatic mode and a deliberate fixed configuration for older firmware.
- Use one stable client identity per enabled GPU. Persist a random installation UUID and combine it with the adapter's existing `hardware_key`, such as the PCI address and hardware IDs. One suitable representation is the first 32 lowercase hexadecimal characters of SHA-256 over `pmn-windows:<installation UUID>:<hardware key>` encoded as UTF-8. Use a reserved key such as `system` for telemetry without a GPU. Preserve assignments when GPU enumeration order changes.
- Sign in to the display portal and generate a key under **PCs → Automatic PC IDs**. Enter that key in Windows settings and store it per user with Windows Credential Manager or user-scoped DPAPI. Keep the key out of the command line, logs and diagnostic exports. The local portal uses HTTP and UDP telemetry remains readable on the network. [Microsoft DPAPI documentation](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata)
- Keep collection in `windows_stats.py` and place discovery, signing and reply handling in the sender. `windows_profile.py` owns the persisted GPU mode and `windows_desktop.py` can display the confirmed assignment for each GPU. Use **Confirmed** after an accepted reply and **Unconfirmed** after a timeout. Display occupied and exhausted slots separately. Automatic mode should retry discovery on an old, unreachable or unpaired display without transmitting a fixed-ID packet.
- Create one IPv4 UDP socket to the configured display and reuse it across samples. Use the same socket for discovery, telemetry and replies. Accept replies from the configured endpoint, compare HMACs in constant time, cap the wait for replies and let Pause and Exit cancel pending waits. Start with one batch per second. Fixed-mode sending keeps its existing behavior and status.

## One slot per Windows PC

In version 1.3.0, leave **Send telemetry** enabled on the chosen GPU only and click **Apply settings**. The other reservations expire after ten seconds. The selected PC and PC0 can still appear as **Offline** in the display portal.

For the next agent update, make **GPU to display** a single choice. Store the PC ID mode and the fixed ID at PC level. Send one sample per interval with system metrics and metrics from the selected GPU. If that GPU is unavailable, keep sending system metrics for the same PC and omit GPU metrics.

Use one persistent automatic client ID per agent installation. When migrating a profile with multiple enabled GPUs, let the user choose one and reuse that GPU's existing client ID as the persistent PC ID so its reservation can carry over. Changing the selected GPU later should keep the same client ID and confirmed slot. The existing UDP format supports this behavior.

## Wire format

Use ASCII fields separated by `|`. The key is exactly 32 lowercase hexadecimal **characters**. Use those ASCII bytes directly as the HMAC-SHA-256 key. Each signature is 64 lowercase hexadecimal characters. Send datagrams without a trailing newline or NUL.

```text
Q|nonce|sig
H|nonce|boot|stamp|mask|sig
T|stamp|client|sig|json
A|boot|stamp|client|result|id|mask|sig
```

1. Generate a fresh 16-byte nonce and encode it as 32 lowercase hexadecimal characters. Sign `Q|nonce` and send `Q`. Verify the signature on `H|nonce|boot|stamp|mask` and check that its nonce matches the outstanding request. The decimal `mask` is a 16-bit snapshot of occupied IDs. Bit 0 represents PC0.
2. Use the returned `boot` and `stamp` for the batch. The stamp is the firmware's monotonic clock in microseconds. The challenge is valid for three seconds. Send at most one sample per client identity in the batch.
3. Build the usual compact JSON v1 sample for each GPU. Set `"id":255` for an automatic request. This value is reserved for the signed `T` frame. The firmware returns the actual PC ID in the reply. Keep the exact serialized JSON below 1024 bytes. Sign `T|boot|stamp|client|json` using those JSON bytes and send `T|stamp|client|sig|json`.
4. Verify the signature on `A|boot|stamp|client|result|id|mask` and match `boot`, `stamp` and `client` to an outstanding sample. `ok` confirms reception and contains an assigned ID between 0 and 15. `busy` means the requested fixed ID is occupied, `full` means no slot is available for automatic assignment, and `stale` means the firmware already accepted a sample with that stamp or a newer one. These responses carry ID `-1`. Retry with a new discovery instead of replaying the old sample. An acknowledgement confirms receipt, while the display selection is managed separately in the **PCs** portal.

Send a fresh `Q` for each batch. The new firmware also accepts a signed fixed ID in the `T` frame if delivery confirmation for fixed IDs is added later. Leave existing fixed-ID JSON v1 streaming available for older displays.

## HMAC test vector

Use the test key `0123456789abcdef0123456789abcdef`. The two blocks list the exact UTF-8 bodies and their corresponding signatures in order.

```text
Q|00000000000000000000000000000001
H|00000000000000000000000000000001|aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa|12345678|1
T|aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa|12345678|bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb|{"v":1,"id":255,"name":"win11"}
A|aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa|12345678|bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb|ok|1|3
```

```text
5a8df7a8510b701bc9f4d9d37ed20698c502173b2e830a15ce91de6e7eca2676
d3e9ad4a80f42012afd4ce392d79e1522ae4a4cf169d30c28398e2fa2bfd95ac
c11e43a06ab782629e2eb1fa53b4bb600bf4728f4007dc2262aec916e1986906
0461d9658cb2838bac1b943251a4ec4f951def45f0f4be9d39fe740022600ffb
```

## Acceptance checks for version 1.3.0

- With Debian actively sending on PC0 and two free slots, start Windows with two enabled GPUs in automatic mode. Each GPU receives a different confirmed ID and appears in **PCs**. Change enumeration order and confirm that the same identities renew their existing reservations.
- Start two paired agents at the same time. Each gets distinct IDs. When PC1–PC7 are occupied, show an exhausted automatic pool even when PC8–PC15 are free. Recover after an occupant stops and its lease expires.
- Restart the Waveshare, rotate its key, and drop an acknowledgement in a local test. Check that the agent rediscovers the display and that a missing or invalid acknowledgement never appears as confirmed.
- Upgrade a Windows 1.2.0 installation. Its fixed IDs still work with the old and new firmware. Verify the build, installer and UDP smoke tests before publishing.
