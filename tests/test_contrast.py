"""글자와 바탕의 명암비 시험: 단계 색 위 글자가 4.5:1 이상인지 (WCAG AA, 작은 글자 기준).

단계 색을 바꾸면 이 시험이 글자색(ui_common.js RANK_TEXT, local.css .home-hero)도 맞는지 알려준다.
실행: python -m unittest tests/test_contrast.py   (저장소 맨 위 폴더에서)
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "static"
MIN_RATIO = 4.5


def luminance(hex_color: str) -> float:
    """WCAG 2 상대 휘도."""
    channels = [int(hex_color.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def js_table(source: str, name: str) -> dict[str, str]:
    """`const NAME = { 0: "#22c55e", "-1": "#94a3b8" }` → {"0": "#22c55e", "-1": "#94a3b8"}."""
    body = re.search(rf"const {name} = \{{([^}}]*)\}}", source).group(1)
    return dict(re.findall(r'"?(-?\d+)"?\s*:\s*"(#[0-9a-fA-F]{6})"', body))


class ContrastTest(unittest.TestCase):
    def test_badges(self):
        js = (STATIC / "ui_common.js").read_text(encoding="utf-8")
        colors = js_table(js, "RANK_COLORS")
        text = js_table(js, "RANK_TEXT")
        default_text = re.search(r'RANK_TEXT\[rank\] \|\| "(#[0-9a-fA-F]{6})"', js).group(1)
        self.assertEqual(set(colors), {"-1", "0", "1", "2", "3"})
        for rank, bg in colors.items():
            fg = text.get(rank, default_text)
            self.assertGreaterEqual(contrast(fg, bg), MIN_RATIO, f"단계 {rank}: {fg} 글자 / {bg} 바탕")

    def test_home_hero(self):
        css = (STATIC / "local.css").read_text(encoding="utf-8")
        base_text = re.search(r"\.home-hero \{[^}]*?[^-]color: (#[0-9a-fA-F]{3,6})", css).group(1)
        rules = re.findall(r"(\.home-hero(?:\.[\w-]+)?) \{([^}]*linear-gradient[^}]*)\}", css)
        self.assertEqual(len(rules), 4)  # 기본(주의), rank-1, rank-3, calm
        for selector, body in rules:
            m = re.search(r"(?:^|;|\s)color: (#[0-9a-fA-F]{3,6})", body)
            fg = m.group(1) if m else base_text
            fg = "#ffffff" if fg.lower() == "#fff" else fg
            for stop in re.findall(r"#[0-9a-fA-F]{6}", body.split("linear-gradient", 1)[1]):
                self.assertGreaterEqual(contrast(fg, stop), MIN_RATIO, f"{selector}: {fg} 글자 / {stop} 바탕")


if __name__ == "__main__":
    unittest.main()
