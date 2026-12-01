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
}


def version(package, assets):
    return next(key.split('/', 1)[1] for key in assets if key.split('/', 1)[0].casefold() == package)


def main(output, packages, manifest):
    output.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(Path(sys.base_prefix) / 'LICENSE.txt', output / 'Python-LICENSE.txt')
    for package, target in [('psutil', 'psutil-LICENSE.txt'), ('pyinstaller', 'PyInstaller-COPYING.txt')]:
        dist = metadata.distribution(package)
        license_file = next(path for path in dist.files
                            if path.name.casefold() in ('license', 'copying.txt') and '.dist-info' in str(path))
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

    for filename, url in UPSTREAM_LICENSES.items():
        with urlopen(url, timeout=20) as response:
            (output / filename).write_bytes(response.read())

    notices = [
        'PMN-Manager source https://github.com/MaarekXL/PMN-Manager',
        'LibreHardwareMonitorLib source https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/tree/v0.9.6',
        'DiskInfoToolkit source https://github.com/Blacktempel/DiskInfoToolkit/tree/25319eae5781e75bcf141e844ceab2afe94d40ea',
        'RAMSPDToolkit-NDD source https://github.com/Blacktempel/RAMSPDToolkit/tree/3b47b960e0830fef344624ad5e389675d5f0a1ce',
        'Mono.Posix.NETStandard https://www.nuget.org/packages/Mono.Posix.NETStandard/1.0.0',
        f'Microsoft .NET Runtime {runtime} source https://github.com/dotnet/runtime',
    ]
    (output / 'SOURCES.txt').write_text('\n'.join(notices) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main(*map(Path, sys.argv[1:]))
