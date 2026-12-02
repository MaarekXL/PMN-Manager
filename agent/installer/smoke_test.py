"""Verify the installer and installed agent on a disposable Windows account or clean machine."""

import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import winreg


STARTUP_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'
STARTUP_VALUE = 'PMNManagerAgent'
UNINSTALL_KEY = (r'Software\Microsoft\Windows\CurrentVersion\Uninstall'
                 r'\{49137844-8017-45CD-BFB5-95737995FC76}_is1')


def registry_value(key, name):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0,
                           winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as handle:
            return winreg.QueryValueEx(handle, name)[0]
    except FileNotFoundError:
        return None


def run(executable, *args, **kwargs):
    return subprocess.run([executable, *args], check=True, timeout=60, **kwargs)


def read_settings(app):
    return json.loads((app / 'settings.json').read_text(encoding='utf-8'))


def sample(agent):
    return json.loads(run(agent, '--installed', '--sample', capture_output=True).stdout)


def receive_packets(receiver):
    for _ in range(2):
        data, _ = receiver.recvfrom(1024)
        packet = json.loads(data)
        assert packet['v'] == 1 and packet['id'] == 6 and packet['name'] == 'PMN Test e', packet
        assert len(data) < 1024 and packet['ram']['total'] > 0, packet


def main(setup, work):
    if registry_value(STARTUP_KEY, STARTUP_VALUE) or registry_value(UNINSTALL_KEY, 'DisplayName'):
        raise RuntimeError('Smoke test requires a Windows account without an existing PMN Agent installation.')
    root = Path(tempfile.mkdtemp(prefix='pmntest-', dir=work)).resolve()
    app = root / 'Agent with spaces'
    agent = app / 'PMN-Agent.exe'
    uninstaller = app / 'unins000.exe'
    elevation = app / 'run-as-administrator'
    silent = ('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART')
    destination = f'/DIR={app}'
    try:
        with (socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver,
              socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as upgraded_receiver):
            receiver.bind(('127.0.0.1', 0))
            receiver.settimeout(12)
            upgraded_receiver.bind(('127.0.0.1', 0))
            upgraded_receiver.settimeout(15)
            port = receiver.getsockname()[1]
            run(setup, *silent, destination, '/TASKS=autostart', '/DISPLAY=127.0.0.1',
                f'/UDPPORT={port}', '/PCID=6', '/PCNAME=PMN Test é', f'/LOG={root / "install.log"}')
            display_name = registry_value(UNINSTALL_KEY, 'DisplayName')
            assert display_name and display_name.startswith('PMN Manager Agent'), display_name
            startup = registry_value(STARTUP_KEY, STARTUP_VALUE)
            assert startup and str(app) in startup and '--tray' in startup, startup
            assert (app / 'sensors' / 'PMN-Sensors.exe').is_file()
            assert (app / 'ui-host' / 'PMN-WebView.exe').is_file()
            assert (app / 'webui' / 'protocol.bin').is_file()
            assert (app / 'licenses' / 'LibreHardwareMonitor-LICENSE.txt').is_file()
            assert not elevation.exists()
            receive_packets(receiver)
            assert sample(agent)['id'] == 6
            settings = read_settings(app)
            assert settings['name'] == 'PMN Test é' and settings['slots'][0]['pc_id'] == 6, settings
            # Use a fresh UDP receiver to prove that the restarted process,
            # rather than a datagram buffered before upgrade, is sending.
            upgraded_port = upgraded_receiver.getsockname()[1]
            run(setup, *silent, destination, '/TASKS=autostart', f'/UDPPORT={upgraded_port}',
                f'/LOG={root / "upgrade.log"}')
            receive_packets(upgraded_receiver)
            settings['port'] = upgraded_port
            assert read_settings(app) == settings

            run(agent, '--stop-installed')
            upgraded_receiver.settimeout(0.1)
            try:
                while True:
                    upgraded_receiver.recvfrom(1024)
            except TimeoutError:
                pass
            upgraded_receiver.settimeout(1.5)
            try:
                upgraded_receiver.recvfrom(1024)
            except TimeoutError:
                pass
            else:
                raise AssertionError('The installed agent continued sending after stop.')

            run(setup, *silent, destination, '/TASKS=!autostart', f'/LOG={root / "disable-startup.log"}')
            assert registry_value(STARTUP_KEY, STARTUP_VALUE) is None
            assert read_settings(app) == settings

            run(setup, *silent, destination, '/TASKS=autostart,administrator')
            assert elevation.is_file() and registry_value(STARTUP_KEY, STARTUP_VALUE)
            run(setup, *silent, destination)
            assert elevation.is_file() and registry_value(STARTUP_KEY, STARTUP_VALUE)
            run(setup, *silent, destination, '/MERGETASKS=!administrator,!autostart')
            assert not elevation.exists() and registry_value(STARTUP_KEY, STARTUP_VALUE) is None
            run(setup, *silent, destination, '/TASKS=administrator')
            assert elevation.is_file() and registry_value(STARTUP_KEY, STARTUP_VALUE) is None
            assert read_settings(app) == settings
    except Exception:
        log = app / 'agent.log'
        if log.is_file():
            print(log.read_text(encoding='utf-8', errors='replace'), file=sys.stderr)
        raise
    finally:
        if uninstaller.is_file():
            run(uninstaller, *silent, f'/LOG={root / "uninstall.log"}')

    assert registry_value(UNINSTALL_KEY, 'DisplayName') is None
    assert registry_value(STARTUP_KEY, STARTUP_VALUE) is None
    assert not agent.exists() and not (app / 'settings.json').exists() and not (app / 'agent.log').exists()
    assert not elevation.exists()
    print(f'Install, UDP, upgrade, sign-in and administrator options, stop and uninstall passed. Logs: {root}')


if __name__ == '__main__':
    main(*map(Path, sys.argv[1:]))
