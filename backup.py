"""
Google Drive への自動バックアップ（任意機能）

在庫データ（品目・履歴・場所・マスタ選択肢）をCSVにまとめたzipファイルを、
Googleサービスアカウントを使ってGoogle Driveの指定フォルダにアップロードする。

環境変数:
- GOOGLE_SERVICE_ACCOUNT_JSON: サービスアカウントの認証情報(JSON)をそのまま1行の文字列で設定
- GOOGLE_DRIVE_FOLDER_ID: バックアップ先のGoogle DriveフォルダID
  （このフォルダをサービスアカウントのメールアドレス宛に「編集者」として共有しておく必要がある）
- BACKUP_RETENTION_COUNT: Drive上に保持するバックアップ世代数（デフォルト30、古いものから自動削除）

上記2つの環境変数が両方設定されている場合のみ有効になる。未設定の場合はis_available()がFalseを返し、
呼び出し側（app.py）は「バックアップ未設定」として機能を無効化する。
"""
import io
import json
import os

SCOPES = ["https://www.googleapis.com/auth/drive.file"]


def is_available():
    return bool(os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")) and bool(os.environ.get("GOOGLE_DRIVE_FOLDER_ID"))


def _get_service():
    from google.oauth2 import service_account
    from googleapiclient.discovery import build

    info = json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"])
    creds = service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def upload_backup(file_bytes: bytes, filename: str) -> str:
    """バックアップzipをアップロードし、古い世代を整理する。戻り値: 作成されたDriveファイルのID"""
    if not is_available():
        raise RuntimeError("GOOGLE_SERVICE_ACCOUNT_JSON / GOOGLE_DRIVE_FOLDER_ID が設定されていません")

    from googleapiclient.http import MediaIoBaseUpload

    folder_id = os.environ["GOOGLE_DRIVE_FOLDER_ID"]
    service = _get_service()
    media = MediaIoBaseUpload(io.BytesIO(file_bytes), mimetype="application/zip", resumable=False)
    file_metadata = {"name": filename, "parents": [folder_id]}
    result = service.files().create(body=file_metadata, media_body=media, fields="id").execute()

    try:
        _prune_old_backups(service, folder_id)
    except Exception:
        # 世代整理の失敗はバックアップ自体の失敗として扱わない
        pass

    return result.get("id")


def _prune_old_backups(service, folder_id):
    keep = int(os.environ.get("BACKUP_RETENTION_COUNT", "30"))
    resp = service.files().list(
        q="'" + folder_id + "' in parents and trashed = false",
        orderBy="createdTime desc",
        fields="files(id, name, createdTime)",
        pageSize=1000,
    ).execute()
    files = resp.get("files", [])
    for f in files[keep:]:
        try:
            service.files().delete(fileId=f["id"]).execute()
        except Exception:
            pass
