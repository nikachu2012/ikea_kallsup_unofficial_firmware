# ikea_kallsup_unofficial_firmware

[English](README.md)

IKEA の Bluetooth スピーカー KALLSUP 用の、非公式の差し替えファームウェア。チップメーカーが公開している SDK から一から作った。
スピーカーのフラッシュを読み出し・保存し・書き込むための道具も入っている。

いまできること: KALLSUP を「呼び込み」用のプレーヤーにする。
本体のフラッシュに入れた 2 つの音のどちらかを、くり返し鳴らし続ける。Bluetooth もスマホも使わない。電源を入れれば鳴る。

スピーカーの SoC（JL7016C8、AC701N 系）向けに JieLi が公開している SDK に、小さな差分と自前のソース 1 本を足して作る。
SDK、ツールチェーン、ビルドしたバイナリはこのリポジトリに入っていない。`scripts/build.sh` が取ってきて、コンテナの中でイメージを作る。

> **状態:** 手元の 1 台で試した。再生、2 つのボタン、電源の入り切り、LED、ボタン操作での書き込みモード、電源オフでの充電は動く。
> 満充電までと、鳴らしながらの充電は、まだ見届けていない。
>
> 純正ファームウェア（Bluetooth を含めて全部）を置き換える。元に戻す方法は、最初の書き込みの前に読み出した、その本体自身のフラッシュのダンプだけ
> （手順の中で作る）。最初の 1 回は、本体を開けて基板にはんだ付けする必要がある。IKEA とも JieLi とも関係のない、個人のプロジェクト。自己責任で。

## できること

| ボタン | 操作 | 動作 |
|---|---|---|
| Sound | 押す | 音量を 1 つ上げる（押すたびにすぐ変わる） |
| Sound | 長押し | もう一方の音に切り替える（電源を入れると、いつも 1 つめの音から） |
| System（電源） | 押す | 音量を 1 つ下げる |
| System | 約 2 秒押し続ける | 電源を切る（短い音が鳴る） |
| System | 切れているときに押す | 電源が入る |
| Sound を押したまま | 切れていて USB-C を抜いた状態で、System を押す（または電池をつなぐ）、両方そのまま約 2 秒 | 書き換え用の書き込みモード（UBOOT）に入る。押している間 LED は青、入ると消える |

- 電池をつないだだけでは電源は入らない。System ボタンで入れる。
- 音量は 16 段階（1 段 3 dB）。最初は 12。電源を切っても覚えている。
- LED: 鳴っている間は点灯（白っぽい色）。音量や音が変わると一瞬消える。電池が減った警告のあとは赤。
- 電池が減ると 1 分ごとに短い音が 2 回鳴る（約 3.4 V）。約 3.3 V で電源が切れる。
- USB-C から充電する。SoC 内蔵の充電回路を、純正と同じ設定（4.2 V、200 mA）で使う。鳴らしている間も充電する。
  切れているときにつなぐと、充電だけする。LED は赤 = 充電中、緑 = 満充電、赤の点滅 = 電池の温度のため止めている。
  そこから鳴らすには System を約 2 秒押し続ける。USB を抜くと電源が切れる。
  USB をつないだまま System で切ったときも、この充電だけの状態になる。
- 電池の温度を純正と同じやり方で見ている。約 0 ℃ 以下か約 45 ℃ 以上では充電を止め、約 10〜30 ℃ に戻ったら再開する。
  約 60 ℃ 以上では電源を切る。温度が正しく読めないときは充電しない。

## 注意

- リチウムイオン電池を充電する。設定値と温度のしきい値は純正ファームと同じだが、確かめたのは 1 台だけで、満充電まではまだ見ていない。
  充電中は目を離さず、熱くなる・膨らむなどの様子があればすぐ USB を抜くこと。
- ピン（アンプの有効化、LED、温度）は手元の 1 台の基板で確かめたもの。基板の版が違うと違うかもしれない。

## 本体に入れるまで

配線を含めた手順の全体は **[docs/flashing.ja.md](docs/flashing.ja.md)**。流れは次のとおり。

1. 本体を開けて、基板のテストパッド（D+、D-、GND、電池の電圧）に Raspberry Pi Pico と USB ケーブルをつなぐ。
   Pico が電源投入の直後に USB_KEY を送ると、SoC のブート ROM が USB の書き込みモード（UBOOT）に入る。
2. `flash/kallsup-flash setup`、`flash/kallsup-flash pico`（最初の 1 回）。
3. `sudo flash/kallsup-flash dump` で、本体のフラッシュを読み出す。**このファイルは必ず残しておく。**
   純正に戻す唯一の手段で、ビルドもこの本体のブート領域と校正値をここから取る。
4. そのダンプと音のファイル 2 つでビルドする（下）。
5. `sudo flash/kallsup-flash write build/out/kallsup_yobikomi_dec.bin` のあと、電池をつなぎ直す。

それ以降は Pico は要らない。パッドにつないだケーブルのまま、Sound を押したまま電源を入れて、`--no-key` を付ける。
USB-C は充電専用なので、パッドのケーブルは残しておく。
書き込みは macOS でしか試していない（docs/flashing.ja.md の最後を参照）。

## ビルド

git、curl、tar、Docker（linux/amd64 のコンテナを動かせること。Apple シリコンでもよい）が必要。

```sh
scripts/build.sh --dump backups/kallsup_YYYYMMDD-HHMMSS.bin --sound1 first.wav --sound2 second.wav
```

- SDK（JieLi 自身の GitLab にある、`sdk.lock` のコミット）を取ってきて `patches/` を当て、`src/yobikomi.c` を加えて、コンテナでビルドする。
  ツールチェーンは JieLi の公開 URL から取ってきて sha256 を確かめる。URL の中身が新しい版に変わっていたら止まるので、
  `jieli-linux-toolchains-20260730.1.tar.xz` を手に入れて `--toolchain` で渡す。
- 音（WAV、AIFF、MP3 など lame が読めるもの。2 つで 2 分くらいまで）は 24 kHz モノラル 32 kbit/s の MP3 にする（`--kbps`、`--rate`）。
- 出力は `build/out/`: `kallsup_yobikomi_dec.bin`（復号した形のイメージ）、`kallsup_yobikomi_raw.bin`
  （本体のチップキーで暗号化した、フラッシュに入る形そのもの）、`tone/`（変換した音。書き込む前に聞いて確かめられる）。
- ダンプは書き込む本体自身のものを使う。ほかの本体のダンプからは、その本体のチップキーのイメージができ、`kallsup-flash` は書き込みを断る。

## 文書

| | |
|---|---|
| [docs/flashing.ja.md](docs/flashing.ja.md) | 配線、最初の読み出しと書き込み、2 回目からの書き込み、純正に戻す、うまくいかないとき |
| [docs/hardware.ja.md](docs/hardware.ja.md) | 基板について分かっていること（ピン、LED、充電、電池の温度、フラッシュの配置、書き込みモード）と出典 |
| [docs/firmware.ja.md](docs/firmware.ja.md) | ファームの作り: SDK への変更とその理由、イメージ、SDK を読んで分かったこと |

## ファイル

| パス | 内容 |
|---|---|
| `src/yobikomi.c` | アプリ: ループ再生、ボタン、音量、LED、起動直後の判定、電池の温度 |
| `patches/0001-kallsup-yobikomi.patch` | SDK への変更（ボード設定、タスク、Bluetooth なしのビルドの修正） |
| `sdk.lock` | `build.sh` が取ってくる SDK とツールチェーン |
| `scripts/` | `build.sh`（ホスト側）と `in-container.sh` |
| `docker/` | ビルド用のコンテナ（Debian、lame） |
| `tools/pack.py` | SDK の出力、音、ダンプからフラッシュのイメージを組む |
| `tools/beep.py` | 電源オフと電池切れの音を作る |
| `tools/third_party/jltech/` | kagaimiq/jl-misctools の CRC と暗号（MIT） |
| `flash/kallsup-flash` | UBOOT 経由でフラッシュを読み出す・確かめる・比べる・書く |
| `flash/fwimage.py`、`flash/jlflash.py` | イメージの検査と、区画ごとの書き込み |
| `flash/pico/usbkey.py` | Raspberry Pi Pico（MicroPython）で USB_KEY を送る |
| `flash/jl-uboot-tool.lock`、`flash/jl-uboot-tool-macos.patch` | `setup` が取ってくる UBOOT のツールと、それに足す macOS 対応 |

## 作り方の方針

- 使ったもの: JieLi の公開 SDK とツールチェーン、JL7016C のデータシートと参考回路図（SDK の `doc/`）、
  kagaimiq 氏が公開している JieLi のフラッシュの形式・暗号・書き込みモードの資料とコード（jielie、jl-misctools、jl-uboot-tool。MIT）、
  公開されている基板メモ、本体での試験（ボタン、アンプの有効化ピン）。
- 純正ファームから読み取った事実: LED のピン・タイマー・色の混ぜ方、充電の設定値、電池の温度を測る場所と方法としきい値。
  事実（ピン番号と値）だけを書き出し、ここのコードはそれをもとに SDK の公開 API で書いた。
  純正ファームのコードやデータ（関数、表、音など）は使っていない。
- 配布しないもの: SDK とツールチェーン（ビルドのときに取ってくる）、それらから作ったもの、
  JieLi のローダー（jl-uboot-tool に含まれる。`setup` が取ってくる）、ダンプ。`patches/` は SDK のファイルへの差分で、前後数行を含む。
- SDK は JieLi 自身が公開しているもの（`sdk.lock`）を使う。代理店などが再配布している同じ版の SDK には、
  `cpu/br28/liba/lib_cpu.a` の `app_main_init()` で認証を確かめ、その販路以外のチップ（KALLSUP のものも）では起動させないものがある。
  それでビルドすると、起動しかけてはリセットするのをくり返し、音が出ない。

## ライセンス

MIT（`LICENSE`）。ただし `tools/third_party/jltech/` は kagaimiq/jl-misctools（MIT、そこの `LICENSE` と `UPSTREAM.txt`）。
SDK とツールチェーンは JieLi のもので、その条件に従う（ここには含まない。SDK のリポジトリにはライセンスのファイルがない）。組み込む音の権利は、使う人の責任で。

## 謝辞

- [kagaimiq](https://github.com/kagaimiq): jielie（JieLi のチップの資料）、jl-misctools、jl-uboot-tool。
- [Tom-Rfid/jieli-usbkey-unbrick](https://github.com/Tom-Rfid/jieli-usbkey-unbrick): Raspberry Pi から USB_KEY を送る方法。
- [CaputoDavide93/Kallsup-Sendspin-Music-Assistant](https://github.com/CaputoDavide93/Kallsup-Sendspin-Music-Assistant): KALLSUP の基板メモ。
