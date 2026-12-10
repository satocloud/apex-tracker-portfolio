# APEX TRACKER Version 2.0

Apex Legendsのランクポイント（RP）を3時間ごとに記録し、日ごとの増減と推移を表示する個人向けダッシュボードです。EC2で運用していたアプリをAWSサーバーレス構成へ移行し、SQLiteの履歴 **1,478件を全属性で照合**しました。インフラはTerraform、テストとアプリ配布はGitHub Actionsで管理しました。

このリポジトリは、2026年12月7日の切替記録を収録した非公開運用版の `main` を基にしたポートフォリオです。ソースと設計例を閲覧でき、ダッシュボードとテストはローカルで実行できます。本番データと本番への接続・配布経路は公開対象から外しています。

## 開発目的・背景

資格学習で得たAWSの知識を、稼働中のアプリの移行と運用に生かすことが目的でした。3時間に一度の収集のためにOSとサーバーを常時管理する負担を軽減し、既存の履歴とJST基準の集計を引き継ぐことを重視しました。Terraformで構成を再現できるようにし、CI/CDでテストと配布を同じ手順で繰り返せるようにしました。

## アプリケーションの画面

現在のランク・RP、本日の増減、今日／7日／30日の推移、直近の取得履歴を表示します。公開版のランク表示にはテキストを使っています。

一時SQLiteに入れた**サンプルデータ**で、公開版をローカル起動して撮影した実画面です。現在のランクとRP、7日間の推移、最近の取得履歴を表示しています。

![サンプルデータで表示したランクダッシュボード。Platinum II、7,184 RP、7日間の推移グラフと取得履歴](docs/images/dashboard-overview.png)

## AWSアーキテクチャ

非公開運用版の切替時の構成です。ブラウザからの閲覧とSchedulerからの定期収集は、別々のLambdaを通ります。

```mermaid
flowchart LR
    Browser["ブラウザ"] -->|HTTPS| CF["CloudFront / Basic認証"]
    CF -->|OAC| S3["S3 静的画面"]
    CF -->|OAC| URL["Function URL / AWS_IAM"]
    URL --> Web["Web Lambda"]
    Web -->|Query| DB[("DynamoDB")]
    Timer["EventBridge Scheduler"] -->|3時間ごと| Collector["Collector Lambda"]
    Collector -->|キー取得| SSM["Parameter Store"]
    Collector -->|HTTPS| API["Apex Legends Status API"]
    Collector -->|条件付き保存| DB
    Monitor["CloudWatch アラーム9件"] --> SNS["SNS メール通知"]
```

CloudWatchは両Lambda、DynamoDB、Schedulerのメトリクスを監視します。配布経路と各サービスの権限は[アーキテクチャと設計判断](docs/architecture.md)に記載しています。

## 使用技術

| 領域 | 使用技術 |
|---|---|
| 収集・集計・表示 | Python、JavaScript、Chart.js、SQLite |
| AWS実行環境 | Lambda（Python 3.13／arm64）、EventBridge Scheduler、DynamoDB |
| 配信・アクセス制御 | S3、CloudFront、CloudFront Functions、Lambda Function URL、IAM、SSM Parameter Store |
| 監視・配布 | CloudWatch、SNS、Terraform、GitHub Actions、OIDC |

## EC2版からサーバーレス版への移行

旧版はEC2のプロセスが収集・表示を行い、履歴をEBS上のSQLiteに保存していました。移行時はSQLiteのバックアップから行を変換し、決定的なキーと条件付き書き込みで重複を防ぎながらDynamoDBに取り込みました。初回644件と最終差分834件を照合した後、旧EC2を停止しました。保持した20 GiBのEBSには保管料金が発生します。月額費用の前後比較は未計測です。

## 技術選定理由

| 要件 | 選択と理由 |
|---|---|
| 低頻度の定期収集 | SchedulerとLambdaで、サーバーの常時稼働を伴わずJST指定の収集と再試行を管理する。 |
| 再試行時のデータ保全 | DynamoDBでプレイヤーごとに履歴を分け、同一予定時刻のイベントを条件付きで保存する。 |
| 静的画面と動的APIの配信 | CloudFrontの同一ドメインにS3とFunction URLを配置し、静的画面だけをキャッシュする。 |
| 旧版との集計互換性 | Web Lambdaが履歴をメモリSQLiteへ展開し、旧版と同じ集計SQLを使う。履歴量に応じて読み取りコストが増える。 |

## 設計上の工夫

- 収集と表示のLambdaを分け、外部APIキーの取得と履歴の書き込みをCollectorに限定しました。
- Schedulerの予定時刻・ARNからイベントを識別し、実際の取得時刻は別属性に記録しました。再試行で取得が遅れても同じ成功履歴を重複保存しません。
- Terraformはインフラ構成を管理し、非公開版のCDはCIで作ったZIPのコミットとハッシュを照合してから配布します。公開版には検証用CIと[CD設計例](docs/cd-example.md)を収録しています。

## 開発実績・検証結果

| 非公開運用版での確認項目 | 2026年12月7日の記録 |
|---|---|
| 移行と定期収集 | 旧履歴1,478件を照合。移行直後は1,508件。12:00 JSTの定期収集で1件保存し、差し引きで1,509件。 |
| 自動テスト | 切替版で98件合格。主に一時SQLiteとAWS・外部APIのモックを使用。 |
| 本番配布・インフラ | GitHub Actionsの手動本番CD成功、1分50秒。切替時点の本番構成に対するTerraform planは `No changes`。 |
| 監視 | CloudWatchアラーム9件がOK、SNSメール購読確認済み。 |
| 性能 | 移行後のクライアント側HTTP応答は単一計測で3.97秒（条件の記録なし）。別途計測したWeb Lambdaのウォーム時処理時間は0.325〜0.375秒。 |

**切替後の非公開の保守改善**では、例外ログのテストを加えた99件合格の記録があります。Webの例外ログ、IAMの権限削減、CloudFrontのセキュリティヘッダー、10件目のCollector起動途絶アラームはいずれもローカルの改善差分で、本番未反映です。上表と公開版のTerraform例は切替時の9件を基準にしています。

## セキュリティ・監視・運用

本番ではCloudFront Functionで利用者をBasic認証し、S3とFunction URLのオリジンアクセスはOACで制限しました。GitHub ActionsはOIDCで短時間だけ有効な権限を取得します。監視では収集エラーと保存先のスロットリングを区別し、通知から確認すべきメトリクスを[運用記録](docs/operations.md)にまとめています。

公開版ではLambdaのAWS接続を無効にし、CDは設計例として掲載しています。SQLite移行CLIはローカルでの変換検証に限り、公開用CIはテストとTerraformの静的検証を実行します。旧ランク画像、本番データ、認証値、非公開版のGit履歴は公開対象から除外しています。

## 現在の課題・今後の改善

- 全履歴のQueryはデータ増加に伴い読み取り量と応答時間が増えるため、負荷を測定して期間指定や事前集計を検討します。
- 切替時の9アラームでは、収集の起動自体が途絶えた場合の検知に課題があります。旧EC2停止後の初回定期収集についても、2026年12月10日時点で確認記録はありません。
- 非公開環境のTerraform stateはローカル管理で、DynamoDB PITRとS3バージョニングは未設定です。本番バックアップからのロールバックも未実施です。

## 生成AIの活用範囲と本人の取り組み

| 担当 | 内容 |
|---|---|
| ChatGPT・Codexの支援 | 設計案の提案、技術調査、Python・Terraform・GitHub Actionsのコード生成、テスト実装、エラー分析、データ移行作業、ドキュメント作成 |
| 本人が判断・実施 | 要件・仕様の決定、構成の比較と採用判断、AWS構築操作、動作確認、デプロイ承認、運用方針の決定 |

## 詳細ドキュメント

- [アーキテクチャと設計判断](docs/architecture.md) ／ [移行と検証記録](docs/migration.md)
- [運用・監視・復旧](docs/operations.md) ／ [CD設計例](docs/cd-example.md)
- [旧ローカル・EC2構成](docs/legacy-local.md)

ローカルで確認するには、Python仮想環境を有効化し、以下を実行します。ブラウザで `http://127.0.0.1:8000` を開くと、DBのない初期状態でも画面を確認できます。

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests
python -m uvicorn web:app --host 127.0.0.1 --port 8000
```

本番での戦績データの提供元は[Apex Legends Status](https://apexlegendsstatus.com)です。EAおよび権利者とは提携していない個人プロジェクトです。同梱ライブラリのライセンスは[Chart.js](static/vendor/Chart.js-LICENSE.md)と[@kurkle/color](static/vendor/kurkle-color-LICENSE.md)に記載しています。プロジェクト本体のライセンスは未指定です。
