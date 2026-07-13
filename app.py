"""
配管材料（パイプ・継手）在庫管理Webアプリ
Flask + SQLAlchemy によるバックエンド。社員間で共有して使うことを想定。
"""
import io
import os
import uuid
from datetime import datetime

from flask import Flask, jsonify, request, send_from_directory

from models import db, Location, Item, Transaction, MasterOption, seed_defaults
import vision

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
        seed_defaults()

    register_routes(app)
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
        if kind not in ("pipe_type", "fitting_shape", "diameter"):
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
        items = q.order_by(Item.category, Item.pipe_type, Item.diameter).all()
        result = [i.to_dict() for i in items]
        if low_stock == "1":
            result = [r for r in result if r["low_stock"]]
        return jsonify(result)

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
        if initial_stock:
            item.stock += int(initial_stock)
            db.session.add(Transaction(
                item_id=item.id, type="add", quantity=int(initial_stock),
                operator=data.get("operator"), note="新規登録"
            ))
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

        item.stock += quantity if ttype == "add" else -quantity
        item.updated_at = datetime.utcnow()
        tx = Transaction(
            item_id=item.id, type=ttype, quantity=quantity,
            operator=data.get("operator"), note=data.get("note"),
            photo_path=data.get("photo_path"),
        )
        db.session.add(tx)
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
