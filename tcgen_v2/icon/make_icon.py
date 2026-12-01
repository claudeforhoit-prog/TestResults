# -*- coding: utf-8 -*-
"""명령 생성기 아이콘(tcgen2.ico, 창 아이콘 PNG)을 만든다. 성능 리포트 생성기와 구분되게 짙은 남색 바탕에 초록 '>_'(명령 줄)와
주황 시계(시작 시각)를 그린다(사용자 요청 2026-12-01 "성능리포트생성기랑 아이콘 똑같으니까 헤깔림"). 사용: python icon/make_icon.py
결과: icon/tcgen2.ico (16~256), icon/tcgen2_64.png. 창 아이콘은 tcgen_app.py 의 ICON_PNG(base64)에 넣는다."""
import base64, io, os
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
S = 1024                                    # 크게 그린 뒤 줄여서 가장자리를 부드럽게 한다


def draw():
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((40, 40, S - 40, S - 40), radius=190, fill=(22, 38, 74, 255))          # 바탕: 짙은 남색
    g, w = (46, 204, 113, 255), 92
    d.line([(200, 300), (420, 500), (200, 700)], fill=g, width=w, joint="curve")             # '>'
    for x, y in ((200, 300), (200, 700), (420, 500)):
        d.ellipse((x - w // 2, y - w // 2, x + w // 2, y + w // 2), fill=g)
    d.rounded_rectangle((470, 660, 680, 750), radius=40, fill=g)                              # '_'
    o, c = (255, 159, 28, 255), (760, 300)                                                    # 시계: 주황
    r = 170
    d.ellipse((c[0] - r, c[1] - r, c[0] + r, c[1] + r), fill=o)
    d.ellipse((c[0] - r + 40, c[1] - r + 40, c[0] + r - 40, c[1] + r - 40), fill=(22, 38, 74, 255))
    d.line([c, (c[0], c[1] - 85)], fill=o, width=40)
    d.line([c, (c[0] + 70, c[1] + 10)], fill=o, width=40)
    d.ellipse((c[0] - 26, c[1] - 26, c[0] + 26, c[1] + 26), fill=o)
    return im


def main():
    big = draw()
    sizes = [16, 24, 32, 48, 64, 128, 256]
    imgs = [big.resize((n, n), Image.LANCZOS) for n in sizes]
    imgs[-1].save(os.path.join(HERE, "tcgen2.ico"), sizes=[(n, n) for n in sizes], append_images=imgs[:-1])
    p64 = os.path.join(HERE, "tcgen2_64.png")
    imgs[sizes.index(64)].save(p64)
    big.resize((256, 256), Image.LANCZOS).save(os.path.join(HERE, "tcgen2_256.png"))
    buf = io.BytesIO()
    imgs[sizes.index(64)].save(buf, format="PNG", optimize=True)
    print("ICON_PNG base64 %d bytes" % len(base64.b64encode(buf.getvalue())))
    with open(os.path.join(HERE, "tcgen2_64.b64"), "w") as f:
        f.write(base64.b64encode(buf.getvalue()).decode("ascii"))


if __name__ == "__main__":
    main()
