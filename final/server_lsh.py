"""지도 서버를 켜면서, 비슷한 과거 화재를 찾는 색인(MinHash · LSH)을 뒤에서 미리 준비하는 실행 파일."""

from __future__ import annotations

import threading
import time

import server
from scripts import similar_fire_lsh


def prepare_index() -> None:
    time.sleep(3)  # 준비하는 동안 컴퓨터가 바빠지므로 첫 화면이 먼저 뜨게 한다. 그 전에 건물을 누르면 그때 바로 준비한다
    try:
        similar_fire_lsh.get_lsh_index()
    except Exception as exc:  # 이 색인이 없어도 지도와 위험도는 그대로 볼 수 있다
        print(f"[주의] 비슷한 과거 화재를 찾는 준비를 하지 못했습니다: {exc}", flush=True)


def main() -> None:
    threading.Thread(target=prepare_index, daemon=True).start()
    server.main(default_path="/index_lsh.html")


if __name__ == "__main__":
    main()
