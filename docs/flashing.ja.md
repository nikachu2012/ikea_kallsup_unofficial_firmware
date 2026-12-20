# 書き込み

[English](flashing.md)

KALLSUP のフラッシュを読み出し、このファームを書き込み、純正に戻す方法。
macOS（Apple シリコン）から 1 台で試した。ほかの OS については最後の「[OS について](#os-について)」を参照。

SoC のブート ROM には USB の書き込みモード（UBOOT）がある。入り方は 2 つ。

- **USB_KEY:** 電源投入の直後に、USB のデータ線へ決まった符号（キー）を送る。純正ファームにはほかの入り方がないので、
  最初の 1 回は、基板に Raspberry Pi Pico をつないで送る。
- **このファームから:** Sound ボタンを押したまま電源を入れる（`--no-key`）。このファームが入っていれば Pico は要らない。

どちらの場合も、PC と SoC は、基板のテストパッドにはんだ付けした USB ケーブルでつなぐ。本体の USB-C は充電専用で、データの端子は SoC につながっていない。

UBOOT に入ると、SoC は USB マスストレージ `4c4a:3442`（「BR28 UBOOT1.00」）として見える。
`kallsup-flash` は、kagaimiq 氏の jl-uboot-tool を通して JieLi の RAM 用ローダーを送り込み、フラッシュを読み書きする。

## 用意するもの

- Raspberry Pi Pico（RP2040、MicroPython 入り）、100 Ω の抵抗 2 本、10 kΩ の抵抗 1 本（4.7 k〜47 k なら可）。
- PC 用の USB ケーブル 1 本。途中を切って、中の線（D+、D-、GND）を基板につなぐ。VBUS（5 V）はつながない（本体は電池で動かす）。
  USB-C の Mac なら、USB-A のケーブルを USB-C → USB-A 変換アダプタで挿せばよい（アダプタの中の抵抗で、Mac がデータ線を有効にする）。
- はんだごて。パッドは基板の裏にある。
- macOS、Python 3、git、`libusb`（`brew install libusb`）。ビルドには Docker。

## 配線

テストパッドの名前は、公開されている基板メモ
（[CaputoDavide93/Kallsup-Sendspin-Music-Assistant の docs/board-notes.md](https://github.com/CaputoDavide93/Kallsup-Sendspin-Music-Assistant/blob/main/docs/board-notes.md)）に合わせた。

| から | 経由 | へ | 役割 |
|---|---|---|---|
| Pico GP6（9 番ピン） | 100 Ω | `USB_DP1` | D+、USB_KEY のクロック |
| Pico GP7（10 番ピン） | 100 Ω | `USB_DM1` | D-、USB_KEY のデータ |
| Pico GND（8 番ピン） | | `GND1` | 共通の GND |
| Pico GP8（11 番ピン） | 10 kΩ | `VCC_BAT` | 電池がつながったことを見る。その瞬間にキーを送り始める |
| PC のケーブルの D+（USB-A の 3 番） | | `USB_DP1` | ホスト |
| PC のケーブルの D-（USB-A の 2 番） | | `USB_DM1` | ホスト |
| PC のケーブルの GND（USB-A の 4 番） | | `GND1` | ホスト |
| PC のケーブルの VBUS（USB-A の 1 番） | | **どこにもつながない** | |

- ケーブルの D+ と D- は、色ではなくテスターの導通で確かめる。
- 最初の手順では、電池のコネクタの抜き挿しを電源スイッチにする。
- PC のケーブルは PC 本体のポートに挿す。ほかの機器とハブを共有しない。キーのすぐあと、SoC はホストが 1 ms ごとに出す信号でクロックを合わせるので、
  混んだシングル TT のハブだとそれが乱れることがある。Pico はハブ経由でよい。
- 線は動かないように固定する。キーを送っている途中で線が外れかけるのが、失敗のいちばんの原因だった。

## 最初に 1 回: ソフトの準備

```sh
flash/kallsup-flash setup     # .venv に Python のパッケージ、build/ に jl-uboot-tool（+ macOS 対応の差分）
flash/kallsup-flash pico      # flash/pico/usbkey.py を Pico にコピー（Pico に MicroPython が入っていること）
```

macOS では、システム設定 → プライバシーとセキュリティ →「アクセサリの接続を許可」を、作業中だけ「常に許可」にする
（「確認」のままだと、新しい USB 機器は承認されるまでデータが通らず、UBOOT は待ってくれない）。終わったら元に戻す。

## 1. 純正ファームを読み出す（必ず残す）

1. 電池を抜いて 10 秒待つ。
2. `sudo flash/kallsup-flash dump`
3. Pico が `WAITING ... plug the battery in now` と出したら、電池を挿す（60 秒以内）。ボタンは押さない。
4. フラッシュ（1 MiB）を 2 回読み、2 回が一致したら `backups/kallsup_YYYYMMDD-HHMMSS.bin` に残る。

**このファイルは大事に保管する。** 純正に戻す唯一の手段で、その本体のチップキー、Bluetooth アドレス、校正値が入っている。ほかの本体のダンプでは代わりにならない。
Bluetooth のペアリング情報も入っていることがあるので、公開しない。

macOS が「ディスクを読めません」と出したら **「無視」**。「初期化」は絶対に押さない。

## 2. ビルド

```sh
scripts/build.sh --dump backups/kallsup_YYYYMMDD-HHMMSS.bin --sound1 first.wav --sound2 second.wav
flash/kallsup-flash check build/out/kallsup_yobikomi_dec.bin
```

## 3. 書き込む

```sh
sudo flash/kallsup-flash write build/out/kallsup_yobikomi_dec.bin
```

読み出しと同じく、始めるときは電池を抜いておく。ツールは次のことをする。

1. イメージを確かめ（配置、CRC）、イメージからチップキーを取る。
2. UBOOT を待ってローダーを送り込む。チップのキーがイメージのキーと違えば、そこで止める。
3. フラッシュ全体を 2 回読み、`backups/flash_YYYYMMDD-HHMMSS.bin` に残す。
4. `0x2000-0xFE000` の中で、違う 4 KiB の区画だけを消して書き、1 区画ずつ読み戻す（その下のブート領域と、上の本体固有のデータには書かない）。
5. もう一度全体を読んで比べる。

`RESULT: ... == image` と出ても、チップはまだ UBOOT のまま。電池を抜いて挿し直す。
電源は切れた状態で待つので、System を押すと鳴る。最初の起動で設定の保存場所を初期化するので、音量は 12 から始まる。

## 2 回目からの書き込み

このファームが入っていれば:

```sh
sudo flash/kallsup-flash write build/out/kallsup_yobikomi_dec.bin --no-key
```

先に USB-C（充電）のケーブルを抜いておく。つながっている間は、電源が切れて見えても SoC は充電の状態で動き続けていて、System を押しても起動し直さないので、
Sound を押していることに気づかない。
Pico はもう要らない。3 本の線は外してよい（残すなら Pico も PC に挿しておく）。基板のパッドにつないだ PC のケーブルは残す。書き込みはいつもこのケーブル経由（USB-C にはデータ線がない）。

そのうえで、ツールが促したら、電源が切れた状態で Sound を押したまま System を押し（または電池をつなぎ）、そのまま約 2 秒押し続ける。
押している間 LED は青、UBOOT に入ると消える。`write` の代わりに `verify` にすると、比べるだけで何も書かない。

## 純正に戻す

```sh
sudo flash/kallsup-flash write backups/kallsup_YYYYMMDD-HHMMSS.bin            # Pico で
sudo flash/kallsup-flash write backups/kallsup_YYYYMMDD-HHMMSS.bin --no-key   # このファームが入っている間なら
```

書き込みに失敗しても、取り返しはつく。UBOOT はフラッシュではなく SoC の ROM にあるので、フラッシュの中身が何であっても Pico のキーで入れる。

## うまくいかないとき

| 症状 | 理由 | 対処 |
|---|---|---|
| `no 4c4a device: UBOOT not reached`（Pico） | 電池を挿すのが遅れた・不安定だった、線が動いた、PC のケーブルが混んだハブにある | 電池を抜いて待ち、やり直す。線を固定する |
| `no 4c4a device`（`--no-key`） | 本体が鳴っていた、または USB-C の充電ケーブルがつながっていた。Sound を押しているかは、SoC が切れた状態から起動するときにしか見ない | USB-C を抜く。電源を切る（System を 2 秒）。それから Sound を押したまま System を押す |
| LED は青から消えたのに `no 4c4a device` | チップは UBOOT に入っているが、PC が気づいていない。PC のケーブルが挿さっていない、またはハブにつないでいる | PC のケーブルを PC 本体のポートに挿す。Pico を D+/D- につないだままなら、Pico も PC に挿しておく（電源が切れていると線を引っぱることがある）。電池をつなぎ直してやり直す |
| Pico が `ABORT: trigger GP8 is already high` | 電池がつながったまま | 抜いてからやり直す |
| Pico が `ABORT: D+ already reads high` | 本体が動いている（純正ファームは D+ をプルアップする） | 電池を抜く |
| ACK のあと純正ファームが起動する | キーが途中で切れた（電池の電圧を見る線かデータ線が外れかけた） | 線を固定する。電圧を見る線だけが不安定なら `--ignore-drops` |
| `run with sudo` | OS のディスクドライバを外すのに root が必要 | sudo を付ける |
| `the image is for chip key ..., this chip has ...` | ほかの本体のダンプでビルドしたイメージ | この本体のダンプでビルドする |

電源の入っていないチップにキーを送らないこと（電池を抜いたまま、電圧を見る線もつながずにキーを送る、など）。
ピンの保護ダイオードを通してチップに電気が回り、中途半端に動いて偽の応答を返す。`kallsup-flash` は `VCC_BAT` を待ってから送り、電源が落ちたら線を手放す。

## OS について

- **macOS:** 試した。UBOOT には pyusb（libusb）でつなぐ。OS のマスストレージのドライバを外すために sudo が要る。`jl-uboot-tool-macos.patch` がこの部分を足す。
- **Linux:** 試していない。jl-uboot-tool は Linux では `/dev/sg*` で UBOOT と話すが、`kallsup-flash` は pyusb で機器を探すので、手直しが要る。
- **Windows:** 試していない。jl-uboot-tool には Windows 用の部分があるが、`kallsup-flash` は bash のスクリプト。
- ビルド（`scripts/build.sh`）は Docker があれば、どこでも動く。
