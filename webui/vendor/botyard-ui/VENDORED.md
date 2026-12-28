# VENDORED.md - 共享 UI kit vendor 记录

- 来源仓库：`E:\Botyard-hand\botyard-ui-common\`（Botyard UI Common 共享静态 UI 包）
- 来源版本：**0.1.0**（`VERSION`）；来源 git commit：`11f6e0d`
- 来源状态说明：共享 kit 已归档（commit 11f6e0d「归档：停止共享 UI kit 维护，保留 0.1.0 基线（按老板澄清取消跨工具统一）」），未发布 0.1.1 / 0.2.0，也没有 `ui-contract.schema.json` 与 `check_ui.py --root/--contract`；本副本按 0.1.0 基线原样 vendor（后续如需升级由组长统一处理）。
- Vendor 目录：`webui/vendor/botyard-ui/`（只读；不得就地修改，改动须回共享包评审后整体重新 vendor）
- 拷贝时间：2026-12-28 11:44:18
- 拷贝方式：整体拷贝共享包目录，排除 `.git/`、`backups/`、`__pycache__/`、`*.pyc`
- 文件数：50 个（不含本 VENDORED.md）；清单与 SHA256 见下表（SHA256 针对 vendor 后文件，也为本副本的锁定值）
- 本地改动：无。build-gui 自己的页面/样式/JS/文案/配置在 `webui/` 下（vendor 之外），不修改本目录任何文件。
- 附注：按 `ARCHIVED.md`，build-gui 已把所需静态资产 vendor 到本目录（自包含，不再引用共享目录）；本副本与共享包 0.1.0 基线一致（未修改任何源文件，仅新增本 VENDORED.md）。
- 附注：build-gui 另外准备了 `webui/ui-contract.json`（锁定关键 data-ui/id/action/场景/文件），当前 0.1.0 kit 的 check_ui 不支持 `--contract`，该契约待共享 kit 升级（或工具支持 `--contract`）后由 `tools/check_ui.py` 自动启用。

## 文件清单（路径 / 字节数 / SHA256）

| 文件 | 字节数 | SHA256 |
|---|---|---|
| `.gitattributes` | 298 | `535105b96745037cdf564d1c53666361143f4474f17d00fb2ba109a7fab96b10` |
| `.gitignore` | 296 | `aaaee8dfb135d3906ffedb3cd0dd69c8feff0b225b3db5f62ed2a64860e0bad3` |
| `ARCHIVED.md` | 541 | `39a2254b66efa932a0943f66a3d171c1ecea4d9a2724970da7532d5d4ec966dd` |
| `assets/icons.svg` | 3982 | `c9882b2ac921b0e70182fe5ff85f8d122dc643753d56fc3767878f29bad4ed42` |
| `assets/README.md` | 1658 | `a9986a49a285d09419e36117d96c3f0ee8f01c9717771f9d34731267f3d1f9ec` |
| `CHANGELOG.md` | 4052 | `3df430d1bea3565205a6b75c01338faaf7315874f24be9069332e8eef9c18ed8` |
| `components/components.css` | 15615 | `19613aa9c27b5880c0b0b9fd2c9812637788f7985028152360ac265fc50d75ca` |
| `components/dialog.html` | 1423 | `6c67657586aacce9438b36a584f8166fa072e9ed1b128ac6e7f40e928affc221` |
| `components/empty-state.html` | 938 | `021ee107e485538e0d65c08c76fde4ccf09608c5b9d2ce3cc6f9210f3929f62b` |
| `components/fixtures/actions.json` | 380 | `de6c715b7523fc3d732e3007018d5cc83a3aab117d9e22fe74956c2c463aff3e` |
| `components/fixtures/labels.json` | 1948 | `389a343fea65c2fa76eb34d9716e61396ce02bd5bdeddfb1e7c633ef8fc7fd7c` |
| `components/fixtures/ui.config.json` | 566 | `5d9322fc21421cf831a80d6b70d1e5cbc403ba35e14cf977b942f6aea2406144` |
| `components/form-controls.html` | 2449 | `a3dd9d1cd2f50914b25977dcf512b1dd734b6d304a0ffb946d6084a463a34f1f` |
| `components/header.html` | 1042 | `2055f95143c8c80c48f896c2a7466b3becdfd23376bb397527a606932f7e744e` |
| `components/log-panel.html` | 2553 | `163186752350e4451e93b084b83bb862ab5aaac4ad5f75014dd1de24307920b3` |
| `components/README.md` | 4358 | `acf80f15152ff92ac3b6190bf21ad0b1956b3df548179825543b61be6480f646` |
| `components/status-bar.html` | 1268 | `a389e95352777ced79e5fa95157a4acf8f19380f87e0c6751d09273bb08451e7` |
| `components/table.html` | 2460 | `051e633dba698dcd83896091c162cc34124bea708e2859f07413e302d952e3d7` |
| `components/tabs.html` | 1887 | `bc79ca97a3ec8fc546125ad447b00c425016594d77e3dd1ed6b5bad4a6a0190f` |
| `components/toast.html` | 1121 | `54e5efe5db7c3e31e39883200eb3156ac800efaa991b435d5ad9132712b1c3c0` |
| `docs/BOTYARD-WEB-UI-SPEC.md` | 33730 | `8eeddb6abf50eb003080ce2943f7234964b20380cb484207c85b397a1d69cdc7` |
| `examples/minimal-shell/actions.js` | 1265 | `11ed8f07de1d3fa9336b0691d8a13c809f02bf88e1738ddee2a98c082d4e3cd2` |
| `examples/minimal-shell/index.html` | 6920 | `5829c623a0f6ce029fc8e056c756fca42856baa1063a8a699289748dccdd686b` |
| `examples/minimal-shell/labels.js` | 1670 | `a9a2d8c979db67e9baa487f8ff09a5d3d67dcd6bbb3442a3e824f0cc8eb03b4d` |
| `examples/minimal-shell/labels.zh-CN.json` | 1367 | `4e2f09c3007ea82ba87ad7f928a71ddfd597af593f65a9a65f5f9913c8ef1c28` |
| `examples/minimal-shell/README.md` | 2603 | `0b10cc59ab9ef2237332c51b8d4fa764a038ae30ab5c2c9f4cebebd2c8185605` |
| `examples/minimal-shell/shell.css` | 502 | `37aae8b883d4c3fbd5e5adef7813f4deaff3bbe9a7f8f1ecff1ca79d56b79624` |
| `examples/minimal-shell/ui.config.json` | 405 | `c2be72478c17edf44be580f2e6957cb0163db6e2254aeee26fac3a32a8e4a30d` |
| `js/README.md` | 2984 | `59bd23d32c677370150d9341d38acf710ee125243a73f04425b9e23044012043` |
| `js/ui-core.js` | 14824 | `a0262bb6457c2432d02b5c8211cbd508bd9cc595cf51b8bad742fb57179c47ea` |
| `preview/labels.zh-CN.json` | 4263 | `bad547f53ba4c4665223a40752248fd3129654995870f126f925c685a4a4585f` |
| `preview/mock.js` | 17869 | `94f54a8ed1ec8d38a7bb3c662b6ca87209ce329e4e68b0ee53fa4297116e09a8` |
| `preview/preview.bat` | 358 | `2a4ad025cd0265010e3c73a185fb6e8f0e73225f20ed1559836211bc0b254076` |
| `preview/preview.css` | 1582 | `b95241bdaa286a7bffacc14be255e50ca1ca200ec2eb498e255e41a0bf94faff` |
| `preview/preview.html` | 17562 | `e2c862680c6998f7375f11d8780161748e655d0286d68fc40cf4d303935c5158` |
| `preview/preview.ps1` | 1314 | `365c392823d4d4e0c5dc105af21650e81234f3b85769cad15e5d4e36dcffd39c` |
| `preview/README.md` | 3787 | `368c25b25c026c11a8b0cc488919dcd5ca197fde304388d9d6a7ef9d835d0654` |
| `preview/ui.config.json` | 1048 | `1261d2e23737638279d1c855061efa846d6f84692f7f99a65f602bbad20622d0` |
| `README.md` | 10551 | `6834e068c7c7f3af86b2bf0c1f725071d61e4846b55ab952d3e1e1d927dc6689` |
| `scripts/package/common.ps1` | 24883 | `d8bd8d1b8a9664bf396fb167dd80a0b8313f64e6bd992822fc520aac29be2afe` |
| `scripts/package/common.sh` | 22356 | `daa6a2488ded461ba78f05241ba294f83ec17efe72999f20ad9157f01f939395` |
| `scripts/package/README.md` | 8621 | `f62459100b68f54fcd439458b592dc5758350be65624ec8f32fe6793d639f5de` |
| `tokens/README.md` | 3109 | `98e756465ac577f0be05e0ce96c2130dcc5f7d7748b550054d995de9b65854b3` |
| `tokens/theme.css` | 5683 | `316ced666893204f5d1b5f18235fe1a1e376def2b7fa41454f1a1a2cb12d5c10` |
| `tools/check_ui.py` | 67033 | `03f8a95434698b5779424459e0b7967bea3d0680c0686566df73a21c27404915` |
| `tools/README.md` | 6981 | `c64c7db1abc865943969958613a121b36675cfc7b4fabe95f9cda3ac78662424` |
| `tools/snapshot_ui.py` | 15750 | `65106f09a19bcb7c14f4247eaed45a7f8df0c6441ce5de8b0d140b42e0be86b8` |
| `tools/tests/test_check_ui.py` | 4941 | `e70fa17ade5d8b5f09764e7f1a28cbf1f7c2577863e2226aacaced37fa35c1a7` |
| `tools/tests/test_snapshot_ui.py` | 3310 | `16374f33fba6b768b2e2a5542970307b0d074e610fe10939544a26f23295b5f5` |
| `VERSION` | 7 | `3d097c315a1c543040f548da4c7051265e94c77211a2411ced1d4621344270de` |
