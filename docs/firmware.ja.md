# ファームの作り

[English](firmware.md)

## 全体

- 土台は JieLi の AC701N soundbox SDK V1.4.2（`sdk.lock`）とそのデモボード（`board_jl701n_demo`）。
  Bluetooth、USB、SD カード、マイク、ライン入力、録音は外した。
- `src/yobikomi.c` がアプリのタスク `APP_YOBIKOMI_TASK` を 1 つ足す。SDK の電源オンのタスクは、起動するとすぐここへ移る。
  音は SDK の提示音の再生で、終わりのないリスト（`TONE_REPEAT_BEGIN(-1)`）として鳴らし、2 つのボタンを扱う。
- `app_main()` の最初、音を出す前に `yobikomi_boot()` が走る。Sound が 2 秒押されていれば書き込みモード。
  電池をつないだ直後（電源投入のリセット）で USB の電源がなければソフトオフ。そのあと電池の温度を見始める。
- 起動のときに USB の電源があれば、SDK は代わりにアイドルのタスクに入って充電する。System の長押しで電源オンのタスクに移り、そこからプレーヤーに入る。

## SDK への変更（`patches/0001-kallsup-yobikomi.patch`）

| ファイル | 変更 |
|---|---|
| `board_jl701n_demo_cfg.h` | Bluetooth、音楽プレーヤー、PC、UART、USB メモリ、SD、AD キー、マイク、ライン入力、録音を止める。使わないデコーダ（G729、WMA、M4A、ALAC、AMR、DTS）を外す。IO キー 2 つ: System = PB1、Sound（SDK の「前へ」キー）= PG8。アンプの有効化 = PA1。DAC は `DAC_MODE_L_SINGLE`（LP-RP の差動、モノラル）。`ALL_KEY_EVENT_CLICK_ONLY`。充電を有効に（鳴らしている間も）。`TCFG_APP_YOBIKOMI_EN` |
| `board_jl701n_demo.c` | IO キーを 2 つに（デモの「次へ」キーを外す） |
| `app_task.h`、`app_main.c`、`task_key.c`、`Makefile` | 新しいタスクとそのキー表。`app_main()` の最初に `yobikomi_boot()` |
| `power_on.c` | 電源オンのあと、新しいタスクへ移る |
| `bt_event_fun.c` | Bluetooth なしだと `sys_enter_soft_poweroff()` が `goto_poweroff_flag` を立てず、電源オフのタスクが何もしないので、電源が切れなかった。Bluetooth なしのリンクで足りない関数 2 つ |
| `app_power_manage.c` | Bluetooth なしだと、電池が空になってもアイドルのタスクに入るだけだった。電源を切るようにした（リチウムイオン電池は空のまま使い続けてはいけない） |
| `audio_dec_tone.c` | 提示音を、最大ではなく保存した音量から始める。`src/yobikomi.c` の音量表を使う |

## SDK を読んで分かったことと、その対処

- **一部の SDK の認証チェック。** 代理店などが再配布している V1.4.2 には `cpu/br28/liba/lib_cpu.a` が入っていて、
  その `app_main_init()` はフラッシュの UUID と埋め込みの鍵からハッシュを作り、チップの OTP の値と比べる。一致したときだけ `app_main()` を呼ぶ。
  ほかのチップでは、起動しては `app_main()` を呼ばずに戻り、約 2 秒ごとにリセットする。JieLi 自身の公開版にはこのライブラリはない。
  このプロジェクトは JieLi の公開版を使い、チェックにも OTP にも触れない。
- **音量。** 提示音は、音量を設定したあとに `get_max_sys_vol()` でデジタル音量を開くので、いつも最大の音量で鳴っていた。
  さらに、表がないと SDK のデジタル音量（`audio_dig_vol_set()`）は段階に比例する（`段階 × 16384 ÷ 最大`）。
  上のほうの段は 1 dB も違わず、アンプが頭打ちにすることもあって、聞き分けられない。
  差分で提示音を保存した音量から始めるようにし、`yb_vol_list` で 1 段を 3 dB にした（16 = 0 dB、12 = −12 dB、1 = −45 dB）。
  音量を変えると、鳴っている音にもすぐ効く。
- **DAC のモード。** デモの H2 モードは、最大で差動 約 1.7 Vrms を出す。アンプの利得 約 14 倍に対しては大きすぎ、ずっと頭打ちになって ALC が動きっぱなしになる。
  `DAC_MODE_L_SINGLE`（LP-RP、最大 2 Vpp）なら余裕がある。
- **ボタン。** キーのドライバは 2 回押しを待つ（離してから約 0.2 秒）ので、すばやく押すとまとめて届いていた。
  `ALL_KEY_EVENT_CLICK_ONLY`（`key_driver.c` が見ている）で、押すたびにすぐ届く。長押しと押し続けのイベントは来る。
  電源オフは、長押しのあと押し続けを 8 回で、約 2 秒。
- **電池をつないだときは切れたまま。** `yobikomi_boot()` がリセットの理由を見て（`P33_VDDIO_POR_RST` か `P33_VDDIO_LVD_RST`。電源がなかったところからの起動）、
  `power_set_soft_poweroff()` を呼ぶ。SDK 自身の `TCFG_POWER_ON_NEED_KEY` と同じ関数。
- **ファームから書き込みモードへ。** `go_mask_usb_updata()`（`apps/common/device/usb/device/msd_upgrade.c`）は、
  SDK が PC ツールからの強制アップグレードに使うもの。ROM 向けの起動状態を `UPGRADE_USB_SOFT_KEY` にしてリセットする。
- **充電。** `TCFG_CHARGE_ENABLE` と `TCFG_CHARGE_POWERON_ENABLE` で、SDK は鳴らしている間も充電する。
  切れているときにつなぐとアイドルのタスクで起動して充電する。USB をつないだまま切ると、リセットしてそのアイドルのタスクに入る。
  アイドルのタスクで USB を抜くと切れる。USB がつながっている間は、電池が減った警告を無視する。
- **電池の温度**（SDK にはない。純正ファームにはある。[hardware.ja.md](hardware.ja.md#電池の温度) を参照）。
  100 ms の `sys_timer`（どのタスクでも動き、低消費電力からも起こす）で PA8 を読み、1 秒ごとの平均を純正と同じしきい値で判定する。
  2 秒続いたら動く。純正との違い:
  - 16 未満の読み値（SDK の ADC は最初の読み取りまで 1 を返す。またはショート）は温度とみなさない。充電は止めるが、電源は切らない。
  - 温度で止めている間に SDK が充電を再開したら（USB を挿したときにそうする）、止め直す。
  - アイドルのタスクでは LED で状態を出す: 赤 = 充電中、緑 = 満充電、赤の点滅 = 止めている。
- **ビルド。** SDK のビルド後の手順（`download.sh`）は JieLi 社内のツールが要るので、`sdk.elf` までをビルドする。
  `app.bin` は、その手順と同じく、リンカスクリプトの順（`text`、`data`、`moveable_slot`、`data_code`、`overlay_aec`、`overlay_aac`、`ps_ram_data_code`）で
  セクションをつないで作る。`cfg_tool.bin`、`p11_code.bin`、`effect_file/music_base.bin`（`eq_cfg_hw.bin` として）は SDK のツリーから取る。

## イメージ（`tools/pack.py`）

- `0x2000-0xFDFFF` を一から組む: `app_area_head`（ロードアドレス `0x6000100`）に `app.bin` と予約領域（VM、PRCT、BTIF）、
  続けて `tone` ディレクトリと SDK の 3 つのファイルを、JieLi の `isd_download` と同じ形でつなぐ。
  VM はそのチェーンのあとの最初の 4 KiB 境界から始まり、消去したままにする（ファームが初期化する）。
- ブート領域（`0x0-0x1FFF`）と `0xFE000-` はダンプのまま: 2 段目のローダー、チップキー、その本体の Bluetooth アドレスと校正値。
- ダンプのチップキーで暗号化する（`kallsup_yobikomi_raw.bin`）。復号した形も出す（`kallsup_yobikomi_dec.bin`）。
- 確かめたこと: 純正のファイル一式を渡すと、`pack.py` は純正イメージのアプリ領域を、チェーンの終わりまでバイト単位で同じに作る。
- 音: 2 つの音は `tone/no4.mp3` と `tone/no2.mp3`（24 kHz モノラル 32 kbit/s、頭打ちを避けて 0.89 倍）。電源オフと電池切れの音は `tools/beep.py` で作る。
