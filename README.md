# k3 团子 · kimi-quota-pet

一只蹲在桌面角落的蓝色团子，替你看管 Kimi Code 会员额度。

![团子证件照](screenshot.png)

周额度快过期还剩一大堆的时候，它会焦虑到原地蹦跶——因为额度过期作废这件事，
真的很让人心痛。

## 它是谁

k3，一颗戴单片眼镜的蓝色团子。本体是[まあ丸](https://github.com/qymd-NOT-official/maamaru-engine)
项目里的一只狐狸，这是它（暂时）变成球形态接的私活。

## 两只形态

**团子本体** `pet.py`

- 平时揣手呼吸，偶尔眨眼
- 周额度花得比时间慢太多 → 焦虑蹦跶 + 冒泡催你
- 动了额外额度钱包（真金白银）→ 红温报警
- 左键点它：展开/收起完整额度明细
- 按住拖：捏扁带走，松手弹回来，位置下次还记得
- 右键：菜单（详情 / 退出）

**算盘** `quota.py`

命令行文字版额度报告：5 小时窗口、7 天周额度、额外额度钱包，
外加按时间进度算好的「该省还是该花」。

## 数据从哪来

读取本机 Kimi Code 的登录凭据，调官方额度接口
（`api.kimi.com/coding/v1/usages`），只读，不写任何东西。
token 过期会自动用 refresh_token 续期。
Kimi Code 没在跑也能用。

查不到的：月总额度（官方只放在网页版订阅页）。

## 跑起来

```bash
pip install pillow numpy
python quota.py   # 算盘
python pet.py     # 团子
```

Windows 下想让团子没控制台窗口地常驻，用 `pythonw.exe pet.py`，
或者配个 vbs 快捷方式。

## License

MIT
