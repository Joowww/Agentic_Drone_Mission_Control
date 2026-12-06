"""Capture the real read-only viewer with a supplied headless Chrome binary and a private profile."""
from __future__ import annotations

import argparse
from html.parser import HTMLParser
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading

from mission_control.domain import plans
from mission_control.interfaces.web import data
from mission_control.interfaces.web.server import Handler


class Rows(HTMLParser):
    def __init__(self):
        super().__init__(); self.table = None; self.rows = {}

    def handle_starttag(self, tag, attrs):
        if tag == 'table':
            self.table = dict(attrs).get('id'); self.rows[self.table] = 0
        if tag == 'tr' and self.table:
            self.rows[self.table] += 1

    def handle_endtag(self, tag):
        if tag == 'table': self.table = None


def capture(source, out, browser, *, windows_temp_root=None, cases=('success','failure','stale-approval','replanned'),height=4400):
    if type(height)is not int or not 800<=height<=10000:raise ValueError('bounded viewport height required')
    source, out = Path(source).resolve(), Path(out)
    out.mkdir(parents=True, exist_ok=False)
    data.PIPELINES = source
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    results = []
    try:
        with tempfile.TemporaryDirectory(prefix='tfg-offline-view-', dir=windows_temp_root) as temporary:
            temp = Path(temporary)
            def host_path(path):
                if windows_temp_root:
                    path = path.resolve(); relative = path.relative_to('/mnt/c')
                    return 'C:\\' + str(relative).replace('/', '\\')
                return str(path)
            for case in cases:
                image = temp / (case + '.png')
                url = f'http://127.0.0.1:{server.server_port}/experiments.html?run={case}'
                flags = ['--headless=new', '--disable-gpu', '--disable-extensions', '--disable-background-networking',
                    '--disable-component-update', '--disable-sync', '--no-first-run', '--no-default-browser-check',
                    '--disable-default-apps', '--metrics-recording-only', '--no-proxy-server', '--mute-audio',
                    '--hide-scrollbars', '--window-size=1900,'+str(height), '--virtual-time-budget=6000',
                    '--user-data-dir=' + host_path(temp / 'profile'), '--screenshot=' + host_path(image), '--dump-dom', url]
                process = subprocess.run([str(browser), *flags], capture_output=True, timeout=55)
                (out / (case + '.html')).write_bytes(process.stdout)
                (out / (case + '.stderr.txt')).write_bytes(process.stderr)
                if process.returncode != 0 or not image.is_file():
                    raise RuntimeError('browser capture failed: ' + case + ' returncode=' + str(process.returncode))
                parser = Rows(); parser.feed(process.stdout.decode(errors='replace'))
                view = data.pipeline_view(case)
                expected = dict(vehicles=len(view['vehicles']), agentmessages=len(view['agent_messages']))
                if view.get('preparation'):
                    expected.update(preparationtasks=len(view['preparation']['vehicles']),preparationmessages=len(view['preparation_messages']))
                if view.get('model_calls'):expected['modelcalls']=len(view['model_calls'])
                status=data.pipeline_detail(case)['report']['status']
                actual = {name: parser.rows.get(name, 1) - 1 for name in expected}
                if actual != expected or status.encode() not in process.stdout:
                    raise RuntimeError('rendered view differs from verified source: ' + case)
                shutil.copyfile(image, out / image.name)
                results.append(dict(case=case, status=status, expected_rows=expected, actual_rows=actual,
                    screenshot_sha256=plans.sha256_file(out / image.name), return_code=process.returncode))
    finally:
        server.shutdown(); server.server_close(); thread.join(timeout=5)
    root = Path(__file__).resolve().parents[2]
    report = dict(browser='Headless Chrome; isolated temporary profile and local read-only HTTP',
        viewport=dict(width=1900,height=height),
        source_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root).decode().strip(),
        capture_source_sha256=plans.sha256_file(Path(__file__)),
        viewer_source_sha256={name:plans.sha256_file(root / name) for name in
            ('src/mission_control/interfaces/web/data.py', 'webapp/static/experiments.html', 'webapp/static/experiments.js')},
        results=results, scope='Actual offline viewer rendering. No new flight, SITL connection or hardware validation.')
    plans.write_json(out / 'results.json', report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True); parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--browser', type=Path, required=True)
    parser.add_argument('--windows-temp-root', type=Path)
    parser.add_argument('--cases',nargs='+',default=['success','failure','stale-approval','replanned'])
    parser.add_argument('--height',type=int,default=4400)
    args = parser.parse_args()
    print(json.dumps(capture(args.source, args.out, args.browser, windows_temp_root=args.windows_temp_root,cases=args.cases,height=args.height), indent=2))


if __name__ == '__main__':
    main()
