from fastapi import APIRouter, Depends

# বাংলা (রিভিউ-ফিক্স): identity সবসময় JWT থেকে — পাথের user_id আর বিশ্বাস নয়।
from core.api.dependencies import get_current_user_token, resolve_target_user

from core.cache.predictive_cache_engine import get_predictive_engine

router = APIRouter(prefix="/cache/predictions", tags=["cache"])


@router.get("/{user_id}")
async def get_predictions(
    user_id: str, current_key: str = "", _user: dict = Depends(get_current_user_token)
):
    # বাংলা (IDOR ফিক্স): আগে যে-কেউ অন্যের predicted cache key/description পড়তে
    # পারত; এখন নিজের subject ছাড়া শুধু admin।
    user_id = resolve_target_user(_user, user_id, "cache-predictions")
    engine = get_predictive_engine()
    preds = engine.predict(user_id=user_id, current_key=current_key)
    return {
        "predictions": [
            {"key": p.key, "confidence": p.confidence, "description": p.description} for p in preds
        ]
    }
