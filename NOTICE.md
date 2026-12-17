# incake · 许可与来源 / Licenses and sources

主程序自有代码采用 GNU AGPL 第 3 版，仅限此版本。
独立适配器沿用 MIT。第三方代码、字体和数据分别沿用各自许可。
如需查阅或修改源码，请取用与应用同一版本的源码包及其中的构建说明。
应用不提供担保，详见 LICENSE。品牌使用说明见 BRANDING.md。

## Application

Copyright © 2026 leslieeeth.

The original incake application code is offered under the GNU Affero General
Public License, version 3 only (AGPL-3.0-only). You may redistribute and
modify it under those terms. It is provided without warranty to the extent
permitted by law. See LICENSE for the complete terms.

Use the matching source archive supplied alongside this build. The source
README contains the build instructions. Third-party terms remain in effect
for the files they cover. See BRANDING.md for how to identify a modified build.

## Components

- incake-connectors is a separately maintained MIT package. Its license is
  in incake_connectors/LICENSE and ThirdParty/CONNECTORS-MIT.txt.
- The bundled china_bean_importers subset and the adapted tariochbctools
  excerpts retain MIT terms. The vendor README records the local changes.
- Adaptations of shadcn/ui controls retain their MIT attribution. The web
  build includes code emitted by Rolldown and Vite. Notices include the
  Rolldown credits to Rollup contributors and Evan Wallace.
- Channel symbols use Lucide (ISC) and its Feather-derived icons (MIT).
  The unmodified Inter font is distributed under SIL OFL 1.1. Microsoft
  fonts named in CSS are system fallbacks and are not included.
- The certifi package and its CA data remain under MPL 2.0. See the
  unmodified source in runtime/lib/python3.12/site-packages/certifi and
  the source archive and checksum for certifi in SOURCE-LOCATIONS.txt.
- The proxy-tools metadata says MIT. Its installed Python module identifies
  BSD. The included two-clause BSD text comes from the matching upstream
  source. Both records are preserved.
- Adobe CMap, glyph and font metric notices, CFFI build tool credits,
  Babel Unicode terms and Werkzeug debugger icon credits are included.
  The Mac distribution omits the Windows and Android binaries from pywebview.

## Where to find the terms

The Mac app contains LICENSE and ThirdParty in Contents/Resources.
The source archive includes license files in packaging/notice_sources,
vendor/china_bean_importers, importers and incake_connectors.
THIRD_PARTY_NOTICES.txt contains the main notice collection.
NATIVE-NOTICES.txt, PYTHON-BUILD-NOTICES.txt and THIRD_PARTY_EXPANDED.txt
contain supplemental texts. SOURCE-LOCATIONS.txt lists upstream archives
and checksums. Some archives cover build tools or optional components.

## Trial layouts / 银行试读格式

The separate data file `core/adapters/csv_trials.json` includes source paths,
commits, modification notices and the original notices for two collections.
Column positions, date rules and amount directions have been adapted for CSV
preview. The adaptations retain the license of each source.

- [Firefly III import configurations](https://github.com/firefly-iii/import-configurations/tree/cea1aa12a6ff5332b5f69a51f409eba5cd4b5135) © 2016 thegrumpydictator@gmail.com. The 87 adapted layouts are available under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
- [bank2ynab](https://github.com/bank2ynab/bank2ynab/blob/9f3b3e89ea3d559d6c8e132d21d59659d45b7e82/bank2ynab/data/bank2ynab.conf). The 93 adapted layouts retain the MIT notice included in the data file.

试读格式对上游列位置、日期规则和金额方向做了转换。每份格式沿用来源许可，详情中可离线查看原始声明。
