"""
配管材料在庫管理アプリ - データモデル定義
"""
from datetime import datetime
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


class Location(db.Model):
    """在庫の保管場所（倉庫・棚など）"""
    __tablename__ = "locations"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), unique=True, nullable=False)
    note = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    items = db.relationship("Item", backref="location", lazy=True)

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "note": self.note,
            "item_count": len(self.items),
        }


class MasterOption(db.Model):
    """管種・継手種・口径・担当者などの選択肢マスタ（ユーザーが追加可能）"""
    __tablename__ = "master_options"

    id = db.Column(db.Integer, primary_key=True)
    kind = db.Column(db.String(30), nullable=False)  # 'pipe_type' | 'fitting_shape' | 'diameter' | 'operator'
    value = db.Column(db.String(50), nullable=False)
    sort_order = db.Column(db.Integer, default=0)

    __table_args__ = (
        db.UniqueConstraint("kind", "value", name="uq_master_kind_value"),
    )

    def to_dict(self):
        return {"id": self.id, "kind": self.kind, "value": self.value}


class Item(db.Model):
    """在庫品目（パイプ or 継手 × 管種 × 口径 × 保管場所 の組み合わせ単位）"""
    __tablename__ = "items"

    id = db.Column(db.Integer, primary_key=True)
    category = db.Column(db.String(10), nullable=False)  # 'pipe' | 'fitting'
    pipe_type = db.Column(db.String(50), nullable=False)  # VP / VU / HIVP など
    fitting_shape = db.Column(db.String(50))  # エルボ / チーズ / ソケット など（継手のみ）
    diameter = db.Column(db.String(20), nullable=False)  # 100A / 75A など
    unit = db.Column(db.String(10), default="本")
    location_id = db.Column(db.Integer, db.ForeignKey("locations.id"))
    stock = db.Column(db.Integer, default=0, nullable=False)
    min_stock = db.Column(db.Integer)  # 発注目安（任意）
    note = db.Column(db.String(255))
    photo_path = db.Column(db.String(255))
    # 手動並び替え用。未設定(None)の間は管種・口径から自動で並び順を決める。
    # 長押しドラッグで並び替えると、そのカテゴリ内の全品目にここへ連番が入る。
    sort_order = db.Column(db.Integer)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    transactions = db.relationship(
        "Transaction", backref="item", lazy=True, cascade="all, delete-orphan",
        order_by="Transaction.created_at.desc()"
    )

    def display_name(self):
        if self.category == "fitting":
            return f"{self.pipe_type} {self.fitting_shape} {self.diameter}"
        return f"{self.pipe_type} {self.diameter}"

    def to_dict(self, with_recent_tx=False):
        d = {
            "id": self.id,
            "category": self.category,
            "pipe_type": self.pipe_type,
            "fitting_shape": self.fitting_shape,
            "diameter": self.diameter,
            "unit": self.unit,
            "location_id": self.location_id,
            "location_name": self.location.name if self.location else None,
            "stock": self.stock,
            "min_stock": self.min_stock,
            "note": self.note,
            "photo_path": self.photo_path,
            "display_name": self.display_name(),
            "low_stock": bool(self.min_stock is not None and self.stock <= self.min_stock),
            "sort_order": self.sort_order,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
        if with_recent_tx:
            d["recent_transactions"] = [t.to_dict() for t in self.transactions[:10]]
        return d


class Transaction(db.Model):
    """使用（持ち出し）・追加（購入）の履歴。登録時にItem.stockを増減させる"""
    __tablename__ = "transactions"

    id = db.Column(db.Integer, primary_key=True)
    item_id = db.Column(db.Integer, db.ForeignKey("items.id"), nullable=False)
    type = db.Column(db.String(10), nullable=False)  # 'add' | 'use'
    quantity = db.Column(db.Integer, nullable=False)
    operator = db.Column(db.String(50))  # 記入した社員名（任意）
    note = db.Column(db.String(255))
    photo_path = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {
            "id": self.id,
            "item_id": self.item_id,
            "type": self.type,
            "quantity": self.quantity,
            "operator": self.operator,
            "note": self.note,
            "photo_path": self.photo_path,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class BackupLog(db.Model):
    """Google Driveバックアップの実行履歴"""
    __tablename__ = "backup_logs"

    id = db.Column(db.Integer, primary_key=True)
    filename = db.Column(db.String(255))
    status = db.Column(db.String(20))  # 'success' | 'error'
    message = db.Column(db.String(500))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {
            "id": self.id,
            "filename": self.filename,
            "status": self.status,
            "message": self.message,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


DEFAULT_MASTER_OPTIONS = {
    "pipe_type": ["VP", "VU", "HIVP", "HT", "SGP", "PE", "SUS"],
    "fitting_shape": [
        "エルボ90°", "エルボ45°", "チーズ", "ソケット", "レジューサー",
        "キャップ", "ユニオン", "バルブソケット", "Y管", "フランジ",
    ],
    "diameter": [
        "13A", "20A", "25A", "30A", "40A", "50A", "65A", "75A",
        "100A", "125A", "150A", "200A",
    ],
    # 担当者は空リストからスタートし、実際に使われた名前が自動で追加されていく
    "operator": [],
}


def seed_defaults():
    """初回起動時にマスタ選択肢のデフォルト値を投入"""
    for kind, values in DEFAULT_MASTER_OPTIONS.items():
        for i, v in enumerate(values):
            exists = MasterOption.query.filter_by(kind=kind, value=v).first()
            if not exists:
                db.session.add(MasterOption(kind=kind, value=v, sort_order=i))
    db.session.commit()
