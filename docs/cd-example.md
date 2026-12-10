# CI と本番配布の設計

[README に戻る](../README.md)

公開版では `main` への push と Pull Request で Python テストと Terraform の書式・構文を検査します。ワークフローの権限は `contents: read` です。[公開版の CI](../.github/workflows/ci.yml)

## 非公開の運用版で行った配布

| 段階 | 処理と目的 |
|---|---|
| 手動承認 | 本番リポジトリ ID、main ブランチ、実行者 ID、初回実行、明示確認を確認してから CI を呼び出す。 |
| 成果物の検証 | Collector、Web、静的ファイルを別々の ZIP にまとめ、マニフェストのコミット SHA と各 ZIP の SHA-256 を照合する。 |
| 一時認証 | 配布ジョブだけが GitHub OIDC トークンを取得する。AWS は audience・subject と各 ID を照合して 15 分間のアクセスを許可する。 |
| 配布 | Collector、Web の順にコードを更新してハッシュを照合し、静的ファイルを配置する。`index.html` を最後に更新し、CloudFront のキャッシュを無効化する。 |

Terraform はインフラと実行権限、CD はアプリの配布を担当します。配布先を限定した IAM ポリシーと OIDC の完全一致条件は [Terraform の設計例](../infra/github_actions.tf) で確認できます。`<REPOSITORY_ID>` などの ID は、どのリポジトリや実行者にも一致しない説明用の値です。

非公開版の本番配布モードで使った開始条件を、識別子を置き換えて示します。

```yaml
if: >-
  github.event_name == 'workflow_dispatch' &&
  github.repository_id == '<REPOSITORY_ID>' &&
  github.ref == 'refs/heads/main' &&
  github.actor_id == '<ACTOR_ID>' &&
  github.run_attempt == '1' &&
  inputs.mode == 'deploy' && inputs.confirm_production
```

## 公開版での検証範囲

公開用リポジトリには配布ワークフロー・配布スクリプト・AWS 認証のステップを含めていません。[AWS プロバイダー](../infra/main.tf) は構成の検証用に、使用するサービスの接続先をループバックに限定しています。

```sh
terraform fmt -check -recursive infra
terraform -chdir=infra init -backend=false -input=false -lockfile=readonly
terraform -chdir=infra validate
```
