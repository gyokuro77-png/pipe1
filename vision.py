"""
写真から管種・継手種・口径を推定する（簡易AI判定機能）

環境変数 ANTHROPIC_API_KEY が設定されている場合のみ有効。
未設定の場合は is_available() が False を返し、呼び出し側は手入力にフォールバックする。

精度は保証されない前提の補助機能。パイプ表面の刻印（VP50、HIVPなど）や
継手の形状を手がかりにClaudeが推定するが、判定できない項目は null を返す。
"""
import base64
import json
import os

_client = None


def is_available():
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def _get_client():
    global _client
    if _client is None:
        from anthropic import Anthropic
        _client = Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    return _client


PROMPT = """あなたは配管資材（給水管・排水管）の在庫管理を手伝う画像認識アシスタントです。
添付された写真は、倉庫にある配管材料（直管 または 継手）です。

以下の項目を写真から可能な限り推定してください。
- category: "pipe"（直管）または "fitting"（継手）
- pipe_type: 管種。例: VP, VU, HIVP, HT, SGP, PE, SUS など。パイプ表面の刻印文字を根拠に判断してください。
- fitting_shape: 継手の形状。例: エルボ90°, エルボ45°, チーズ, ソケット, レジューサー, キャップ, ユニオン, バルブソケット, Y管, フランジ など。category が pipe の場合は null。
- diameter: 口径・呼び径。例: 13A, 20A, 25A, 50A, 75A, 100A, 150A など。刻印や見た目のスケール感から推定してください。
- confidence: "high" | "medium" | "low" （全体的な判定の自信度）
- note: 判断根拠や、判定できなかった理由の簡単なメモ（日本語、40文字以内）

判定できない項目は null にしてください。憶測で断定せず、わからなければ素直に null にしてください。

出力は必ず以下のJSON形式のみで、他の文章は一切含めないでください。
{"category": "pipe" または "fitting" または null, "pipe_type": string または null, "fitting_shape": string または null, "diameter": string または null, "confidence": "high"/"medium"/"low", "note": string}
"""


def analyze_image(image_bytes: bytes, media_type: str = "image/jpeg") -> dict:
    """画像を解析し、推定結果のdictを返す。利用不可/エラー時は分かる範囲の情報とerrorキーを返す。"""
    if not is_available():
        return {"error": "ANTHROPIC_API_KEY が設定されていないため、自動判定は利用できません。手入力してください。"}

    try:
        client = _get_client()
        b64 = base64.b64encode(image_bytes).decode("utf-8")
        resp = client.messages.create(
            model="claude-sonnet-4-5",
            max_tokens=500,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {"type": "base64", "media_type": media_type, "data": b64},
                        },
                        {"type": "text", "text": PROMPT},
                    ],
                }
            ],
        )
        text = resp.content[0].text.strip()
        # コードブロックで返ってきた場合の保険
        if text.startswith("```"):
            text = text.strip("`")
            if text.startswith("json"):
                text = text[4:]
        result = json.loads(text)
        return result
    except Exception as e:
        return {"error": f"自動判定に失敗しました: {e}"}
