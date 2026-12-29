"""윈도우에서 서버를 실제로 켜 보고 확인한다. 진짜 키는 쓰지 않는다."""
import json, os, re, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

FINAL = Path(__file__).resolve().parents[2] / "final"
OUT = Path(__file__).resolve().parent / "out"; OUT.mkdir(exist_ok=True)
sys.stdout.reconfigure(encoding="utf-8")
bad = []


def say(name, ok, note=""):
    print(("[됨]    " if ok else "[안 됨] ") + name, note, flush=True)
    if not ok:
        bad.append(name)


def start(log, *args, cwd=FINAL, env=None):
    f = open(OUT / log, "wb")
    return subprocess.Popen([sys.executable, str(FINAL / "server_lsh.py"), "--no-browser", *args], cwd=cwd, stdout=f, stderr=subprocess.STDOUT, env={**os.environ, "PYTHONUNBUFFERED": "1", **(env or {})})


def get(url, data=None):
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"} if data else {})
    t = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read(), time.perf_counter() - t
    except urllib.error.HTTPError as e:
        return e.code, e.read(), time.perf_counter() - t


def wait(port):
    for _ in range(100):
        try:
            return get(f"http://127.0.0.1:{port}/")[0]
        except OSError:
            time.sleep(0.1)


read = lambda log: (OUT / log).read_bytes().decode("cp949", errors="replace")
a = start("1.txt"); say("서버 켜기", wait(8000) == 200)
for host in ("127.0.0.1", "localhost"):
    s, body, t = get(f"http://{host}:8000/api/buildings/tile?x=12729&y=4575"); say(f"조치원 칸 ({host})", s == 200, f"{len(body) / 1e6:.1f}MB {t:.2f}초")
s, body, t = get("http://127.0.0.1:8000/api/vworld/search?q=" + urllib.parse.quote("조치원역")); say("검색", s == 200 and json.loads(body)["items"], f"{t:.2f}초")
s, body, t = get("http://127.0.0.1:8000/api/fires/similar", json.dumps({"static_basket": ["장소중:단독주택", "장소대:주거"], "env_items": ["계절:겨울"], "address": "세종특별자치시 조치원읍", "usage": "단독주택"}).encode()); say("비슷한 화재", s == 200, f"{t:.1f}초(준비 포함), 준비 {json.loads(body).get('lsh_stats', {}).get('index_build_sec')}초")
s, body, t = get("http://127.0.0.1:8000/api/weather?lat=36.6&lon=127.3"); say("진짜 날씨", s == 200, body.decode()[:170])
b = start("2.txt"); time.sleep(3); text = read("2.txt"); say("두 번째로 켜면 다른 포트", "8001번으로" in text, re.sub(r"\s+", " ", text)[:200]); b.kill()
a.kill(); a.wait()
print("--- 서버 창\n" + "\n".join(read("1.txt").splitlines()[:14]))

# 메모장이 저장한 .env + 일부러 틀린 키로 진짜 브이월드에 묻는다
env = FINAL / ".env"
for enc in ("utf-8-sig", "cp949"):
    env.write_bytes("VWORLD_API_KEY=00000000-0000-0000-0000-000000000000\r\n# 브이월드 키\r\n".encode(enc))
    c = start("3.txt", "--port", "8020", cwd=Path.home()); wait(8020)
    say(f".env ({enc})", "브이월드 API  : 활성화됨" in read("3.txt"))
    for name, path in (("검색", "/api/vworld/search?q=" + urllib.parse.quote("서울시청")), ("지도", "/api/buildings/tile?x=12700&y=4694")):
        s, body, t = get("http://127.0.0.1:8020" + path); msg = body.decode()
        say(f"틀린 키로 {name}: 이유를 알려 줌", s == 502 and "00000000-0000" not in msg, f"{s} {t:.1f}초 {msg[:200]}")
    say("서버 창에 키 없음", "00000000-0000" not in read("3.txt")); c.kill(); c.wait()
print("--- 서버 창\n" + "\n".join(x for x in read("3.txt").splitlines() if "[" in x)[-900:])
r = subprocess.run([sys.executable, "scripts/check_keys.py"], cwd=FINAL, capture_output=True, timeout=200); print("--- check_keys\n" + r.stdout.decode("cp949", "replace")[:900], r.stderr.decode("cp949", "replace")[-600:])
env.unlink()
print("문제:", bad or "없음"); sys.exit(bool(bad))
