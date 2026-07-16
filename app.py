"""
配管材料（パイプ・継手）在庫管理Webアプリ
Flask + SQLAlchemy によるバックエンド。社員間で共有して使うことを想定。
"""
import csv
import io
import os
import re
import threading
import time as time_module
import uuid
import zipfile
from datetime import datetime, timedelta

from flask import Flask, Response, jsonify, request, send_from_directory

from models import db, Location, Item, Transaction, MasterOption, BackupLog, seed_defaults
import backup
import vision

MASTER_KINDS = ("pipe_type", "fitting_shape", "diameter", "operator")


def _diameter_sort_key(diameter_str):
    """口径文字列(例: '100A', '75', '50A')から数値部分を取り出す。数値が無ければ0。"""
    m = re.search(r"\d+(\.\d+)?", diameter_str or "")
    return float(m.group()) if m else 0.0


def _sort_items_for_display(items_list):
    """管種でグループ化しつつ口径を大きい順に並べる。
    そのカテゴリ内のいずれかの品目に手動並び順(sort_order)が設定されていれば、
    そちらを優先する（長押しドラッグでの手動並び替え結果）。
    """
    manual_exists = any(i.sort_order is not None for i in items_list)
    if manual_exists:
        return sorted(
            items_list,
            key=lambda i: (
                i.sort_order if i.sort_order is not None else 10 ** 9,
                i.pipe_type,
                -_diameter_sort_key(i.diameter),
            ),
        )
    return sorted(
        items_list,
        key=lambda i: (i.pipe_type, -_diameter_sort_key(i.diameter), i.fitting_shape or ""),
    )


def _ensure_sort_order_column():
    """items.sort_order列が無い既存DBに対して、後方互換のため自動でALTER TABLEする"""
    from sqlalchemy import inspect, text

    try:
        inspector = inspect(db.engine)
        if "items" not in inspector.get_table_names():
            return
        columns = [c["name"] for c in inspector.get_columns("items")]
        if "sort_order" not in columns:
            db.session.execute(text("ALTER TABLE items ADD COLUMN sort_order INTEGER"))
            db.session.commit()
    except Exception:
        db.session.rollback()

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
# instance/ 配下にDBと写真をまとめておくことで、永続ディスクを使う場合は
# ひとつマウントするだけでデータ・写真の両方を保持できるようにしている。
# 無料プランなどディスクを使わない構成では、このディレクトリの中身は
# インスタンス再起動時に失われる（＝写真は一時利用のみと割り切る）前提。
UPLOAD_DIR = os.path.join(BASE_DIR, "instance", "uploads")
STATIC_DIR = os.path.join(BASE_DIR, "static")
try:
    os.makedirs(UPLOAD_DIR, exist_ok=True)
except OSError:
    pass

# 無料プラン（512MB RAM / 0.1 CPU 程度）でも軽く動くよう、
# 解析・保存前に写真を縮小する。これによりメモリ使用量・保存容量・
# Anthropic APIへ送る画像サイズ（＝レイテンシとコスト）を抑える。
PHOTO_MAX_DIMENSION = int(os.environ.get("PHOTO_MAX_DIMENSION", "1280"))
PHOTO_JPEG_QUALITY = int(os.environ.get("PHOTO_JPEG_QUALITY", "82"))


def _shrink_image(raw_bytes: bytes):
    """写真を縮小してJPEGに変換する。失敗時は元のバイト列とmime typeをそのまま返す。"""
    try:
        from PIL import Image, ImageOps

        img = Image.open(io.BytesIO(raw_bytes))
        img = ImageOps.exif_transpose(img)  # スマホ写真の回転情報を正しく反映
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        img.thumbnail((PHOTO_MAX_DIMENSION, PHOTO_MAX_DIMENSION))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=PHOTO_JPEG_QUALITY, optimize=True)
        return buf.getvalue(), "image/jpeg", ".jpg"
    except Exception:
        # Pillowが使えない/未対応形式などの場合は元データを使う
        return raw_bytes, None, None


def _maybe_start_backup_scheduler(app):
    """常時起動しているサーバー（自宅サーバー/Docker/有料プランなど）向けの簡易自動バックアップ。

    無料プランのようにアイドル時にスリープするホスティングでは、このスレッドはスリープ中
    動かないため確実には動作しない。その場合は外部のcronサービス（cron-job.orgなど）から
    POST /api/backup/run を定期的に叩く方式を推奨する（README参照）。
    AUTO_BACKUP_SCHEDULE=1 かつ Google Drive設定が揃っている場合のみ有効。
    """
    if os.environ.get("AUTO_BACKUP_SCHEDULE") != "1":
        return
    if not backup.is_available():
        return

    target_hour = int(os.environ.get("BACKUP_HOUR_JST", "3"))

    def loop():
        last_run_date = None
        while True:
            time_module.sleep(300)  # 5分ごとにチェック
            now_jst = datetime.utcnow() + timedelta(hours=9)
            if now_jst.hour == target_hour and last_run_date != now_jst.date():
                with app.app_context():
                    try:
                        zip_bytes = app._build_backup_zip()
                        filename = "pipe_inventory_backup_" + now_jst.strftime("%Y%m%d_%H%M%S") + ".zip"
                        file_id = backup.upload_backup(zip_bytes, filename)
                        db.session.add(BackupLog(filename=filename, status="success", message="自動バックアップ: " + str(file_id)))
                        db.session.commit()
                    except Exception as e:
                        db.session.add(BackupLog(filename=None, status="error", message="自動バックアップ失敗: " + str(e)))
                        db.session.commit()
                last_run_date = now_jst.date()

    threading.Thread(target=loop, daemon=True).start()


def create_app():
    app = Flask(__name__, static_folder=STATIC_DIR, static_url_path="/static")

    db_url = os.environ.get("DATABASE_URL", "sqlite:///" + os.path.join(BASE_DIR, "instance", "inventory.db"))
    if db_url.startswith("postgres://"):
        db_url = db_url.replace("postgres://", "postgresql://", 1)
    os.makedirs(os.path.join(BASE_DIR, "instance"), exist_ok=True)

    app.config["SQLALCHEMY_DATABASE_URI"] = db_url
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    app.config["MAX_CONTENT_LENGTH"] = 15 * 1024 * 1024  # 15MB (写真アップロード用)

    db.init_app(app)

    with app.app_context():
        db.create_all()
        _ensure_sort_order_column()
        seed_defaults()

    register_routes(app)
    _maybe_start_backup_scheduler(app)
    return app


def register_routes(app):

    # ---------- フロントエンド配信 ----------
    @app.route("/")
    def index():
        return send_from_directory(STATIC_DIR, "index.html")

    @app.route("/uploads/<path:filename>")
    def uploaded_file(filename):
        return send_from_directory(UPLOAD_DIR, filename)

    # ---------- ヘルス ----------
    @app.route("/api/health")
    def health():
        return jsonify({"status": "ok", "photo_ai_available": vision.is_available()})

    # ---------- 場所(Location) ----------
    @app.route("/api/locations", methods=["GET"])
    def list_locations():
        locs = Location.query.order_by(Location.name).all()
        return jsonify([l.to_dict() for l in locs])

    @app.route("/api/locations", methods=["POST"])
    def create_location():
        data = request.get_json(force=True)
        name = (data.get("name") or "").strip()
        if not name:
            return jsonify({"error": "場所名を入力してください"}), 400
        if Location.query.filter_by(name=name).first():
            return jsonify({"error": "同じ名前の場所が既に存在します"}), 400
        loc = Location(name=name, note=data.get("note"))
        db.session.add(loc)
        db.session.commit()
        return jsonify(loc.to_dict()), 201

    @app.route("/api/locations/<int:loc_id>", methods=["PUT"])
    def update_location(loc_id):
        loc = Location.query.get_or_404(loc_id)
        data = request.get_json(force=True)
        if "name" in data and data["name"].strip():
            loc.name = data["name"].strip()
        if "note" in data:
            loc.note = data["note"]
        db.session.commit()
        return jsonify(loc.to_dict())

    @app.route("/api/locations/<int:loc_id>", methods=["DELETE"])
    def delete_location(loc_id):
        loc = Location.query.get_or_404(loc_id)
        if loc.items:
            return jsonify({"error": "この場所に紐づく在庫品目があるため削除できません"}), 400
        db.session.delete(loc)
        db.session.commit()
        return jsonify({"ok": True})

    # ---------- マスタ選択肢 ----------
    @app.route("/api/master/<kind>", methods=["GET"])
    def list_master(kind):
        opts = MasterOption.query.filter_by(kind=kind).order_by(MasterOption.sort_order, MasterOption.value).all()
        return jsonify([o.to_dict() for o in opts])

    @app.route("/api/master/<kind>", methods=["POST"])
    def add_master(kind):
        if kind not in MASTER_KINDS:
            return jsonify({"error": "不正な種別です"}), 400
        data = request.get_json(force=True)
        value = (data.get("value") or "").strip()
        if not value:
            return jsonify({"error": "値を入力してください"}), 400
        existing = MasterOption.query.filter_by(kind=kind, value=value).first()
        if existing:
            return jsonify(existing.to_dict())
        opt = MasterOption(kind=kind, value=value, sort_order=9999)
        db.session.add(opt)
        db.session.commit()
        return jsonify(opt.to_dict()), 201

    @app.route("/api/master/<kind>/<int:opt_id>", methods=["PUT"])
    def rename_master(kind, opt_id):
        if kind not in MASTER_KINDS:
            return jsonify({"error": "不正な種別です"}), 400
        opt = MasterOption.query.get_or_404(opt_id)
        data = request.get_json(force=True)
        new_value = (data.get("value") or "").strip()
        if not new_value:
            return jsonify({"error": "値を入力してください"}), 400
        old_value = opt.value
        if new_value == old_value:
            return jsonify(opt.to_dict())
        if MasterOption.query.filter_by(kind=kind, value=new_value).first():
            return jsonify({"error": "同じ値が既に存在します"}), 400

        opt.value = new_value

        # 既存データにも反映（在庫品目・履歴はマスタとFK連携していないテキスト保持のため）
        if kind == "pipe_type":
            Item.query.filter_by(pipe_type=old_value).update({"pipe_type": new_value})
        elif kind == "diameter":
            Item.query.filter_by(diameter=old_value).update({"diameter": new_value})
        elif kind == "fitting_shape":
            Item.query.filter_by(fitting_shape=old_value).update({"fitting_shape": new_value})
        elif kind == "operator":
            Transaction.query.filter_by(operator=old_value).update({"operator": new_value})

        db.session.commit()
        return jsonify(opt.to_dict())

    @app.route("/api/master/<kind>/<int:opt_id>", methods=["DELETE"])
    def delete_master(kind, opt_id):
        if kind not in MASTER_KINDS:
            return jsonify({"error": "不正な種別です"}), 400
        opt = MasterOption.query.get_or_404(opt_id)
        db.session.delete(opt)
        db.session.commit()
        return jsonify({"ok": True})

    # ---------- 品目(Item) ----------
    @app.route("/api/items", methods=["GET"])
    def list_items():
        q = Item.query
        category = request.args.get("category")
        pipe_type = request.args.get("pipe_type")
        diameter = request.args.get("diameter")
        location_id = request.args.get("location_id")
        keyword = request.args.get("q")
        low_stock = request.args.get("low_stock")

        if category:
            q = q.filter(Item.category == category)
        if pipe_type:
            q = q.filter(Item.pipe_type == pipe_type)
        if diameter:
            q = q.filter(Item.diameter == diameter)
        if location_id:
            q = q.filter(Item.location_id == int(location_id))
        if keyword:
            like = "%" + keyword + "%"
            q = q.filter(
                db.or_(
                    Item.pipe_type.like(like),
                    Item.fitting_shape.like(like),
                    Item.diameter.like(like),
                    Item.note.like(like),
                )
            )
        items = q.all()
        # 管種でグループ化しつつ口径を大きい順に自動整列（手動並び替え済みならそちらを優先）
        pipes_sorted = _sort_items_for_display([i for i in items if i.category == "pipe"])
        fittings_sorted = _sort_items_for_display([i for i in items if i.category == "fitting"])
        result = [i.to_dict() for i in pipes_sorted + fittings_sorted]
        if low_stock == "1":
            result = [r for r in result if r["low_stock"]]
        return jsonify(result)

    @app.route("/api/items/reorder", methods=["POST"])
    def reorder_items():
        """長押しドラッグで並び替えた結果を保存する。指定カテゴリ内の全品目に連番を振る"""
        data = request.get_json(force=True)
        category = data.get("category")
        ordered_ids = data.get("ordered_ids") or []
        if category not in ("pipe", "fitting"):
            return jsonify({"error": "category は pipe または fitting を指定してください"}), 400
        for idx, item_id in enumerate(ordered_ids):
            item = Item.query.get(item_id)
            if item and item.category == category:
                item.sort_order = idx
        db.session.commit()
        return jsonify({"ok": True})

    @app.route("/api/items/reset-order", methods=["POST"])
    def reset_order():
        """手動並び替えを解除し、自動並び替え（管種・口径順）に戻す"""
        data = request.get_json(force=True)
        category = data.get("category")
        if category not in ("pipe", "fitting"):
            return jsonify({"error": "category は pipe または fitting を指定してください"}), 400
        Item.query.filter_by(category=category).update({"sort_order": None})
        db.session.commit()
        return jsonify({"ok": True})

    @app.route("/api/items/<int:item_id>", methods=["GET"])
    def get_item(item_id):
        item = Item.query.get_or_404(item_id)
        return jsonify(item.to_dict(with_recent_tx=True))

    def _find_or_create_item(data, create_if_missing=True):
        """category+pipe_type+fitting_shape+diameter+location_id の組み合わせでItemを検索/新規作成"""
        category = data.get("category")
        pipe_type = (data.get("pipe_type") or "").strip()
        fitting_shape = (data.get("fitting_shape") or "").strip() or None
        diameter = (data.get("diameter") or "").strip()
        location_id = data.get("location_id")

        if category not in ("pipe", "fitting"):
            raise ValueError("category は pipe または fitting を指定してください")
        if not pipe_type or not diameter:
            raise ValueError("管種と口径は必須です")
        if category == "fitting" and not fitting_shape:
            raise ValueError("継手の場合は継手種を指定してください")

        q = Item.query.filter_by(
            category=category, pipe_type=pipe_type, diameter=diameter, location_id=location_id
        )
        if category == "fitting":
            q = q.filter_by(fitting_shape=fitting_shape)
        else:
            q = q.filter(Item.fitting_shape.is_(None))
        item = q.first()

        if item is None and create_if_missing:
            item = Item(
                category=category,
                pipe_type=pipe_type,
                fitting_shape=fitting_shape if category == "fitting" else None,
                diameter=diameter,
                unit=data.get("unit") or ("本" if category == "pipe" else "個"),
                location_id=location_id,
                stock=0,
                min_stock=data.get("min_stock"),
                note=data.get("note"),
            )
            db.session.add(item)
            db.session.flush()

            # マスタに存在しない値なら自動追加（次回から選択肢に出る）
            for kind, val in (("pipe_type", pipe_type), ("diameter", diameter), ("fitting_shape", fitting_shape)):
                if val and not MasterOption.query.filter_by(kind=kind, value=val).first():
                    db.session.add(MasterOption(kind=kind, value=val, sort_order=9999))
        return item

    @app.route("/api/items", methods=["POST"])
    def create_item():
        data = request.get_json(force=True)
        try:
            item = _find_or_create_item(data, create_if_missing=True)
        except ValueError as e:
            db.session.rollback()
            return jsonify({"error": str(e)}), 400
        # 初期在庫数が指定されていれば加算
        initial_stock = data.get("initial_stock")
        operator = (data.get("operator") or "").strip() or None
        if initial_stock:
            item.stock += int(initial_stock)
            db.session.add(Transaction(
                item_id=item.id, type="add", quantity=int(initial_stock),
                operator=operator, note="新規登録"
            ))
        if operator and not MasterOption.query.filter_by(kind="operator", value=operator).first():
            db.session.add(MasterOption(kind="operator", value=operator, sort_order=9999))
        db.session.commit()
        return jsonify(item.to_dict()), 201

    @app.route("/api/items/<int:item_id>", methods=["PUT"])
    def update_item(item_id):
        item = Item.query.get_or_404(item_id)
        data = request.get_json(force=True)
        for field in ("location_id", "min_stock", "note", "unit"):
            if field in data:
                setattr(item, field, data[field])
        item.updated_at = datetime.utcnow()
        db.session.commit()
        return jsonify(item.to_dict())

    @app.route("/api/items/<int:item_id>", methods=["DELETE"])
    def delete_item(item_id):
        item = Item.query.get_or_404(item_id)
        db.session.delete(item)
        db.session.commit()
        return jsonify({"ok": True})

    # ---------- 使用/追加トランザクション ----------
    @app.route("/api/items/<int:item_id>/transactions", methods=["POST"])
    def add_transaction(item_id):
        item = Item.query.get_or_404(item_id)
        data = request.get_json(force=True)
        ttype = data.get("type")
        quantity = data.get("quantity")

        if ttype not in ("add", "use"):
            return jsonify({"error": "type は add または use を指定してください"}), 400
        try:
            quantity = int(quantity)
        except (TypeError, ValueError):
            return jsonify({"error": "数量は整数で指定してください"}), 400
        if quantity <= 0:
            return jsonify({"error": "数量は1以上で指定してください"}), 400

        if ttype == "use" and item.stock - quantity < 0:
            return jsonify({"error": "在庫が不足しています（現在庫: " + str(item.stock) + "）"}), 400

        operator = (data.get("operator") or "").strip() or None

        item.stock += quantity if ttype == "add" else -quantity
        item.updated_at = datetime.utcnow()
        tx = Transaction(
            item_id=item.id, type=ttype, quantity=quantity,
            operator=operator, note=data.get("note"),
            photo_path=data.get("photo_path"),
        )
        db.session.add(tx)

        # 担当者名を管種・口径などと同様にマスタへ自動登録（次回から候補に出る）
        if operator and not MasterOption.query.filter_by(kind="operator", value=operator).first():
            db.session.add(MasterOption(kind="operator", value=operator, sort_order=9999))

        db.session.commit()
        return jsonify({"item": item.to_dict(), "transaction": tx.to_dict()}), 201

    @app.route("/api/transactions", methods=["GET"])
    def list_transactions():
        limit = int(request.args.get("limit", 50))
        txs = Transaction.query.order_by(Transaction.created_at.desc()).limit(limit).all()
        result = []
        for t in txs:
            d = t.to_dict()
            d["item_display_name"] = t.item.display_name() if t.item else None
            result.append(d)
        return jsonify(result)

    # ---------- CSV入出力（Excel連携） ----------
    ITEMS_CSV_FIELDS = [
        "category", "category_label", "pipe_type", "fitting_shape", "diameter",
        "location", "stock", "unit", "min_stock", "note",
    ]
    TX_CSV_FIELDS = ["created_at", "type", "type_label", "item_display_name", "quantity", "operator", "note"]
    LOCATIONS_CSV_FIELDS = ["name", "note"]
    MASTER_CSV_FIELDS = ["kind", "value"]

    def _csv_bytes(rows, fieldnames):
        """Excelで文字化けしないようUTF-8 BOM付きでCSVバイト列を作る"""
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        for r in rows:
            writer.writerow(r)
        return buf.getvalue().encode("utf-8-sig")

    def _items_csv_rows():
        items = Item.query.order_by(Item.category, Item.pipe_type, Item.diameter).all()
        rows = []
        for i in items:
            rows.append({
                "category": i.category,
                "category_label": "パイプ" if i.category == "pipe" else "継手",
                "pipe_type": i.pipe_type,
                "fitting_shape": i.fitting_shape or "",
                "diameter": i.diameter,
                "location": i.location.name if i.location else "",
                "stock": i.stock,
                "unit": i.unit or "",
                "min_stock": i.min_stock if i.min_stock is not None else "",
                "note": i.note or "",
            })
        return rows

    def _transactions_csv_rows(limit=None):
        q = Transaction.query.order_by(Transaction.created_at.desc())
        if limit:
            q = q.limit(limit)
        rows = []
        for t in q.all():
            rows.append({
                "created_at": t.created_at.strftime("%Y-%m-%d %H:%M:%S") if t.created_at else "",
                "type": t.type,
                "type_label": "使用" if t.type == "use" else "追加",
                "item_display_name": t.item.display_name() if t.item else "",
                "quantity": t.quantity,
                "operator": t.operator or "",
                "note": t.note or "",
            })
        return rows

    def _locations_csv_rows():
        return [{"name": l.name, "note": l.note or ""} for l in Location.query.order_by(Location.name).all()]

    def _master_csv_rows():
        opts = MasterOption.query.order_by(MasterOption.kind, MasterOption.sort_order, MasterOption.value).all()
        return [{"kind": o.kind, "value": o.value} for o in opts]

    @app.route("/api/export/items.csv")
    def export_items_csv():
        data = _csv_bytes(_items_csv_rows(), ITEMS_CSV_FIELDS)
        return Response(data, mimetype="text/csv", headers={
            "Content-Disposition": "attachment; filename=inventory_items.csv"
        })

    @app.route("/api/export/transactions.csv")
    def export_transactions_csv():
        data = _csv_bytes(_transactions_csv_rows(), TX_CSV_FIELDS)
        return Response(data, mimetype="text/csv", headers={
            "Content-Disposition": "attachment; filename=inventory_transactions.csv"
        })

    @app.route("/api/import/items", methods=["POST"])
    def import_items_csv():
        if "file" not in request.files:
            return jsonify({"error": "CSVファイルがありません"}), 400
        raw = request.files["file"].read()

        text = None
        for enc in ("utf-8-sig", "utf-8", "cp932", "shift_jis"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            return jsonify({"error": "文字コードを判定できませんでした（UTF-8またはShift-JISで保存してください）"}), 400

        reader = csv.DictReader(io.StringIO(text))
        required = {"category", "pipe_type", "diameter", "stock"}
        if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
            return jsonify({"error": "CSVには最低限 " + ", ".join(sorted(required)) + " 列が必要です"}), 400

        operator = (request.form.get("operator") or "").strip() or "CSVインポート"
        created, updated, errors = 0, 0, []

        for idx, row in enumerate(reader, start=2):  # 1行目はヘッダー
            try:
                category = (row.get("category") or "").strip()
                if category not in ("pipe", "fitting"):
                    raise ValueError("categoryはpipeかfittingを指定してください")
                pipe_type = (row.get("pipe_type") or "").strip()
                fitting_shape = (row.get("fitting_shape") or "").strip() or None
                diameter = (row.get("diameter") or "").strip()
                if not pipe_type or not diameter:
                    raise ValueError("pipe_typeとdiameterは必須です")
                if category == "fitting" and not fitting_shape:
                    raise ValueError("継手にはfitting_shapeが必要です")

                loc_name = (row.get("location") or "").strip()
                location_id = None
                if loc_name:
                    loc = Location.query.filter_by(name=loc_name).first()
                    if not loc:
                        loc = Location(name=loc_name)
                        db.session.add(loc)
                        db.session.flush()
                    location_id = loc.id

                q = Item.query.filter_by(category=category, pipe_type=pipe_type, diameter=diameter, location_id=location_id)
                q = q.filter_by(fitting_shape=fitting_shape) if category == "fitting" else q.filter(Item.fitting_shape.is_(None))
                item = q.first()

                stock_raw = (row.get("stock") or "0").strip()
                new_stock = int(float(stock_raw)) if stock_raw else 0

                if item is None:
                    item = Item(
                        category=category,
                        pipe_type=pipe_type,
                        fitting_shape=fitting_shape if category == "fitting" else None,
                        diameter=diameter,
                        location_id=location_id,
                        unit=(row.get("unit") or "").strip() or ("本" if category == "pipe" else "個"),
                        stock=0,
                        note=(row.get("note") or "").strip() or None,
                    )
                    min_stock_raw = (row.get("min_stock") or "").strip()
                    item.min_stock = int(float(min_stock_raw)) if min_stock_raw else None
                    db.session.add(item)
                    db.session.flush()
                    created += 1
                    for kind, val in (("pipe_type", pipe_type), ("diameter", diameter), ("fitting_shape", fitting_shape)):
                        if val and not MasterOption.query.filter_by(kind=kind, value=val).first():
                            db.session.add(MasterOption(kind=kind, value=val, sort_order=9999))
                else:
                    updated += 1
                    note_val = (row.get("note") or "").strip()
                    if note_val:
                        item.note = note_val
                    unit_val = (row.get("unit") or "").strip()
                    if unit_val:
                        item.unit = unit_val
                    min_stock_raw = (row.get("min_stock") or "").strip()
                    if min_stock_raw:
                        item.min_stock = int(float(min_stock_raw))

                delta = new_stock - item.stock
                if delta != 0:
                    db.session.add(Transaction(
                        item_id=item.id, type="add" if delta > 0 else "use",
                        quantity=abs(delta), operator=operator, note="CSVインポートによる在庫調整",
                    ))
                    item.stock = new_stock
                item.updated_at = datetime.utcnow()
            except Exception as e:
                errors.append(str(idx) + "行目: " + str(e))
                continue

        if operator and not MasterOption.query.filter_by(kind="operator", value=operator).first():
            db.session.add(MasterOption(kind="operator", value=operator, sort_order=9999))

        db.session.commit()
        return jsonify({"created": created, "updated": updated, "errors": errors})

    # ---------- Google Driveバックアップ ----------
    def _build_backup_zip():
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("items.csv", _csv_bytes(_items_csv_rows(), ITEMS_CSV_FIELDS))
            zf.writestr("transactions.csv", _csv_bytes(_transactions_csv_rows(), TX_CSV_FIELDS))
            zf.writestr("locations.csv", _csv_bytes(_locations_csv_rows(), LOCATIONS_CSV_FIELDS))
            zf.writestr("master_options.csv", _csv_bytes(_master_csv_rows(), MASTER_CSV_FIELDS))
        return buf.getvalue()

    # 内蔵スケジューラ（_maybe_start_backup_scheduler）からも同じzip生成ロジックを使えるようにする
    app._build_backup_zip = _build_backup_zip

    @app.route("/api/backup/status")
    def backup_status():
        last = BackupLog.query.order_by(BackupLog.created_at.desc()).first()
        return jsonify({
            "available": backup.is_available(),
            "last_backup": last.to_dict() if last else None,
        })

    @app.route("/api/backup/run", methods=["POST"])
    def backup_run():
        required_token = os.environ.get("BACKUP_API_TOKEN")
        if required_token and request.headers.get("X-Backup-Token") != required_token:
            return jsonify({"error": "認証に失敗しました"}), 403
        if not backup.is_available():
            return jsonify({"error": "Google Driveバックアップが設定されていません（GOOGLE_SERVICE_ACCOUNT_JSON / GOOGLE_DRIVE_FOLDER_ID）"}), 400
        try:
            zip_bytes = _build_backup_zip()
            filename = "pipe_inventory_backup_" + datetime.utcnow().strftime("%Y%m%d_%H%M%S") + ".zip"
            file_id = backup.upload_backup(zip_bytes, filename)
            db.session.add(BackupLog(filename=filename, status="success", message="Drive file id: " + str(file_id)))
            db.session.commit()
            return jsonify({"ok": True, "filename": filename, "drive_file_id": file_id})
        except Exception as e:
            db.session.add(BackupLog(filename=None, status="error", message=str(e)))
            db.session.commit()
            return jsonify({"error": "バックアップに失敗しました: " + str(e)}), 500

    # ---------- 写真アップロード & AI判定 ----------
    @app.route("/api/photo/analyze", methods=["POST"])
    def analyze_photo():
        if "photo" not in request.files:
            return jsonify({"error": "写真ファイルがありません"}), 400
        f = request.files["photo"]
        raw_bytes = f.read()

        image_bytes, shrunk_media_type, shrunk_ext = _shrink_image(raw_bytes)
        if shrunk_media_type:
            media_type = shrunk_media_type
            ext = shrunk_ext
        else:
            media_type = f.mimetype or "image/jpeg"
            ext = os.path.splitext(f.filename or "")[1].lower() or ".jpg"
            if ext not in (".jpg", ".jpeg", ".png", ".webp", ".heic"):
                ext = ".jpg"

        fname = uuid.uuid4().hex + ext
        fpath = os.path.join(UPLOAD_DIR, fname)
        photo_path = None
        try:
            with open(fpath, "wb") as fh:
                fh.write(image_bytes)
            photo_path = "/uploads/" + fname
        except OSError:
            # 書き込みに失敗しても判定自体は継続する（写真の保存は必須要件ではない）
            photo_path = None

        result = vision.analyze_image(image_bytes, media_type=media_type)
        result["photo_path"] = photo_path
        return jsonify(result)

    @app.errorhandler(404)
    def handle_not_found(e):
        if request.path.startswith("/api/"):
            return jsonify({"error": "not found"}), 404
        return send_from_directory(STATIC_DIR, "index.html")


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)
