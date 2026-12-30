from app.agent.wording import fixed_phrases
from app.providers.fake_speech import FakeTts
from app.providers.tts.cached import CachedTts, sentences


def test_sentences():
    assert sentences("Hello. Can I take your name? Thanks!") == ["Hello.", "Can I take your name?", "Thanks!"]


async def test_prewarmed_sentences_skip_tts_and_others_do_not_stay_cached():
    inner = FakeTts()
    tts = CachedTts(inner)
    count = await tts.prewarm(fixed_phrases())
    assert count == len({s for phrase in fixed_phrases() for s in sentences(phrase)})
    inner.spoken.clear()
    await tts.synthesize("Could you say that again?")
    assert inner.spoken == []  # served from cache
    await tts.synthesize("Name: Jane Smith.")
    assert inner.spoken == ["Name: Jane Smith."]
    assert not tts.cached("Name: Jane Smith.")  # caller details are never cached
