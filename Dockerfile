FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN mkdir -p /app/instance /app/uploads

ENV PORT=5000
ENV WEB_CONCURRENCY=1
EXPOSE 5000

# instance(DB)とuploads(写真)を永続化したい場合は、
# この2つのディレクトリに対してホスティング先のボリューム/永続ディスクを割り当ててください。
# 無料/低スペックプラン(512MB RAM・0.1CPU程度)を想定し、デフォルトはworker 1・timeout 60秒。
# 有料プランで増強した場合は WEB_CONCURRENCY 環境変数でワーカー数を増やせます。
CMD ["sh", "-c", "gunicorn -w ${WEB_CONCURRENCY:-1} --timeout 60 -b 0.0.0.0:${PORT:-5000} app:app"]
