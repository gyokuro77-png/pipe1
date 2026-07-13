# 無料プラン(512MB RAM / 0.1 CPU程度)でも動くよう、デフォルトはworker 1・timeout 60秒。
# 有料プランに上げた場合はWEB_CONCURRENCY環境変数でワーカー数を増やせます。
web: gunicorn -w ${WEB_CONCURRENCY:-1} --timeout 60 -b 0.0.0.0:$PORT app:app
