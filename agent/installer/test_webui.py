"""Verify that the shipped template is rendered by Microsoft WebUI 3."""

from importlib.metadata import version
from pathlib import Path
import sys

from microsoft_webui import Renderer


def main(directory):
    assert version('microsoft-webui') == '3.3.0'
    renderer = Renderer.from_file(str(directory / 'protocol.bin'))
    rendered = renderer.render_text({
        'page': 'overview', 'machine': '<PMN & PC>', 'destination': '127.0.0.1:42100',
        'cards': [{'key': 'gpu-1', 'vendor': 'intel', 'name': 'Intel Arc A750'}],
    })
    for text in ('&lt;PMN &amp; PC&gt;', '127.0.0.1:42100', 'Intel Arc A750',
                 'data-vendor="intel"', 'settings.css', 'settings.js', 'script-src'):
        assert text in rendered, text
    for asset in ('protocol.bin', 'p-mark.webp', 'settings.css', 'settings.js', 'hanken.woff2', 'unbounded.woff2'):
        assert (directory / asset).stat().st_size > 0, asset
    print('Microsoft WebUI 3 runtime, escaping, GPU rendering, shell policy and bundled assets verified.')


if __name__ == '__main__':
    main(Path(sys.argv[1]))
