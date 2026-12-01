"""Include license notices for the packages selected by the Windows build."""

import importlib.metadata as metadata
import json
from pathlib import Path
import shutil
import sys
from urllib.request import urlopen


UPSTREAM_LICENSES = {
    'LibreHardwareMonitor-LICENSE.txt':
        'https://raw.githubusercontent.com/LibreHardwareMonitor/LibreHardwareMonitor/v0.9.6/LICENSE',
    'LibreHardwareMonitor-THIRD-PARTY-NOTICES.txt':
        'https://raw.githubusercontent.com/LibreHardwareMonitor/LibreHardwareMonitor/v0.9.6/THIRD-PARTY-NOTICES.txt',
    'Mono.Posix-LICENSE.txt': 'https://raw.githubusercontent.com/mono/mono/main/LICENSE',
    'pystray-COPYING.LGPL.txt': 'https://raw.githubusercontent.com/moses-palmer/pystray/v0.19.5/COPYING.LGPL',
    'pystray-COPYING.GPL.txt': 'https://raw.githubusercontent.com/moses-palmer/pystray/v0.19.5/COPYING',
    'Microsoft-WebUI-LICENSE.txt': 'https://raw.githubusercontent.com/microsoft/webui/v3.3.0/LICENSE',
    'Hanken-Grotesk-OFL.txt': 'https://raw.githubusercontent.com/google/fonts/main/ofl/hankengrotesk/OFL.txt',
    'Unbounded-OFL.txt': 'https://raw.githubusercontent.com/google/fonts/main/ofl/unbounded/OFL.txt',
}


def version(package, assets):
    return next(key.split('/', 1)[1] for key in assets if key.split('/', 1)[0].casefold() == package)


def main(output, packages, manifest, webview_manifest):
    output.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(Path(sys.base_prefix) / 'LICENSE.txt', output / 'Python-LICENSE.txt')
    for package, target in [('psutil', 'psutil-LICENSE.txt'), ('pyinstaller', 'PyInstaller-COPYING.txt'),
                            ('pillow', 'Pillow-LICENSE.txt'), ('six', 'six-LICENSE.txt')]:
        dist = metadata.distribution(package)
        license_file = next(path for path in dist.files
                            if path.name.casefold() in ('license', 'license.txt', 'copying.txt')
                            and '.dist-info' in str(path))
        shutil.copyfile(dist.locate_file(license_file), output / target)

    assets = json.loads(manifest.read_text(encoding='utf-8'))
    framework = next(iter(assets['project']['frameworks'].values()))
    runtime = next(item['version'].split(',')[0].lstrip('[')
                   for item in framework['downloadDependencies']
                   if item['name'] == 'Microsoft.NETCore.App.Runtime.win-x64')
    dotnet = packages / 'microsoft.netcore.app.runtime.win-x64' / runtime
    for filename in ('LICENSE.TXT', 'THIRD-PARTY-NOTICES.TXT'):
        shutil.copyfile(dotnet / filename, output / f'dotnet-{filename}')
    libs = assets['libraries']
    shutil.copyfile(packages / 'hidsharp' / version('hidsharp', libs) / 'LICENSE.txt',
                    output / 'HidSharp-LICENSE.txt')

    webview_assets = json.loads(webview_manifest.read_text(encoding='utf-8'))
    webview_version = version('microsoft.web.webview2', webview_assets['libraries'])
    webview = packages / 'microsoft.web.webview2' / webview_version
    for filename in ('LICENSE.txt', 'NOTICE.txt'):
        shutil.copyfile(webview / filename, output / f'WebView2-{filename}')
    desktop = packages / 'microsoft.windowsdesktop.app.runtime.win-x64' / runtime
    shutil.copyfile(desktop / 'LICENSE', output / 'dotnet-WindowsDesktop-LICENSE.txt')

    for filename, url in UPSTREAM_LICENSES.items():
        with urlopen(url, timeout=20) as response:
            (output / filename).write_bytes(response.read())

    notices = [
        'PMN-Manager source https://github.com/MaarekXL/PMN-Manager',
        'LibreHardwareMonitorLib source https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/tree/v0.9.6',
        'DiskInfoToolkit source https://github.com/Blacktempel/DiskInfoToolkit/tree/25319eae5781e75bcf141e844ceab2afe94d40ea',
        'RAMSPDToolkit-NDD source https://github.com/Blacktempel/RAMSPDToolkit/tree/3b47b960e0830fef344624ad5e389675d5f0a1ce',
        'Mono.Posix.NETStandard https://www.nuget.org/packages/Mono.Posix.NETStandard/1.0.0',
        'pystray 0.19.5 source https://github.com/moses-palmer/pystray/tree/v0.19.5',
        'Microsoft WebUI 3.3.0 source https://github.com/microsoft/webui/tree/v3.3.0',
        f'Microsoft WebView2 SDK {webview_version} https://www.nuget.org/packages/Microsoft.Web.WebView2/{webview_version}',
        f'Microsoft .NET Runtime {runtime} source https://github.com/dotnet/runtime',
    ]
    (output / 'SOURCES.txt').write_text('\n'.join(notices) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main(*map(Path, sys.argv[1:]))
