from delivery_products import product_category


def test_product_category_from_campaign_contract():
    assert product_category("art_track", None) == "artists_art"
    assert product_category("art_track", "hitsdesiempre") == "hits_art"
    assert product_category("art_track", "cancionerorock") == "rock_art"
    assert product_category("lyric_video", "hitsdesiempre") == "hits_lyrics"
    assert product_category("lyric_video", "cancionerorock") == "rock_lyrics"
    assert product_category("lyric_video", "musicanuestra") == "musica_lyrics"
    assert product_category("lyric_video", " MusicaNuestra ") == "musica_lyrics"
    # MúsicaNuestra only ships lyric videos: an art track keeps the artist default.
    assert product_category("art_track", "musicanuestra") == "artists_art"
    assert product_category("lyric_video", None) is None
