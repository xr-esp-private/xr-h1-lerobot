"""Both HTTP listeners must stop with an open SSE client on old/new Uvicorn."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import httpx


def test_shutdown_with_open_sse(tmp_path):
    sockets=[socket.socket(),socket.socket()]
    try:
        for s in sockets:s.bind(('127.0.0.1',0))
        ports=[s.getsockname()[1] for s in sockets]
    finally:
        for s in sockets:s.close()
    (tmp_path/'config').mkdir()
    (tmp_path/'config/local.json').write_text(json.dumps({'role':'trainer','name':'shutdown-fixture',
        'host':'127.0.0.1','bind_host':'127.0.0.1','port':ports[0],'peer_port':ports[1],'min_free_bytes':0}))
    root=Path(__file__).resolve().parents[1]
    with (tmp_path/'server.log').open('w') as log:
        proc=subprocess.Popen([sys.executable,'-m','xr_lerobot.cli','serve','--root',str(tmp_path)],
            stdout=log,stderr=subprocess.STDOUT,env={**os.environ,'PYTHONPATH':str(root/'src')})
        try:
            url='http://127.0.0.1:'+str(ports[0])
            with httpx.Client(timeout=2,trust_env=False) as client:
                deadline=time.monotonic()+10
                while time.monotonic()<deadline:
                    try:
                        if client.get(url+'/api/v1/health').status_code==200:break
                    except httpx.HTTPError:pass
                    assert proc.poll() is None,(tmp_path/'server.log').read_text()
                    time.sleep(.05)
                else:raise AssertionError('Fixture server failed to start')
                with client.stream('GET',url+'/api/v1/leader/events') as response:
                    assert response.status_code==200
                    assert next(response.iter_lines())=='event: state'
                    before=time.monotonic();proc.terminate();code=proc.wait(timeout=8)
                    assert code==0,(tmp_path/'server.log').read_text()
                    assert time.monotonic()-before<8
        finally:
            if proc.poll() is None:proc.kill();proc.wait()
