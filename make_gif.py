# -*- coding: utf-8 -*-
"""离线渲染 README 用的 demo.gif：待机呼吸 → 眨眼 → 焦虑蹦跶（带气泡+额度环）。"""
import math

from PIL import Image

import pet

FPS = 15
N = 45                      # 3 秒一循环
BG = (240, 242, 246)


def main():
    frames = []
    mono_oy = 0.0
    for i in range(N):
        t = i / FPS
        anxious = t >= 1.5
        mood = "anxious" if anxious else "ok"
        period, amp = (1.0, 0.065) if anxious else (2.6, 0.035)
        breath = math.sin(t * 2 * math.pi / period) * amp
        sx, sy = 1.0 + breath * 0.6, 1.0 - breath
        hop_y = 0.0
        if anxious:
            cyc = (t - 1.5) % 1.2
            if cyc < 0.55:
                p = cyc / 0.55
                hop_y = -26 * 4 * p * (1 - p)
                squash = 0.16 * math.exp(-((p - 0.02) ** 2) / 0.002) \
                    + 0.16 * math.exp(-((p - 0.98) ** 2) / 0.002)
                sy *= 1 - squash
                sx *= 1 + squash * 0.7
        eye = 0.12 if 0.7 <= t % 1.5 < 0.83 else 1.0
        bubble = ["要花不完了！还剩 90%"] if anxious else None
        mono_oy += ((-hop_y * 0.15) - mono_oy) * 0.2
        img = pet.draw_frame(mood, sx, sy, hop_y, eye, 0.0, bubble, t,
                             ring_frac=0.9, mono_oy=mono_oy)
        frame = Image.new("RGB", (pet.W, pet.H), BG)
        frame.paste(img, (0, 0), img)
        frames.append(frame.convert("P", palette=Image.ADAPTIVE, colors=256))
    frames[0].save("demo.gif", save_all=True, append_images=frames[1:],
                   duration=1000 // FPS, loop=0, optimize=True)
    print("demo.gif written,", N, "frames")


if __name__ == "__main__":
    main()
