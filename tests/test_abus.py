"""Garde-fous du bot : code /artisan, limites d'usage, secrets dans le journal. Tout est hors ligne."""

import json
import time

CODE = "Chaudiere-Bleue-4821"


def msg(chat_id, texte=None, date=None, **champs):
    m = {"chat": {"id": chat_id}, **champs}
    if texte is not None:
        m["text"] = texte
    if date is not None:
        m["date"] = date
    return m


def textes(telegram, chat_id):
    return [p["text"] for m, p in telegram.envoyes if m == "sendMessage" and p["chat_id"] == chat_id]


# ---------------------------------------------------------------- /artisan

def test_artisan_code_absent_faux_bon(charger_bot, monkeypatch):
    bot, _, telegram = charger_bot()
    monkeypatch.setattr(bot, "CODE_ARTISAN", "")
    bot.traiter(msg(1, "/artisan"))
    bot.traiter(msg(1, "/artisan "))
    assert not bot.FICHIER_ARTISAN.exists()                 # variable absente ou vide : personne n'est accepté
    monkeypatch.setattr(bot, "CODE_ARTISAN", CODE)
    bot.traiter(msg(1, "/artisan"))
    bot.traiter(msg(1, f"/artisan {CODE.lower()}"))
    assert not bot.FICHIER_ARTISAN.exists()
    bot.traiter(msg(5, f"/artisan@faux_bot  {CODE} "))
    assert bot.artisan() == 5


def test_artisan_essais_limites(charger_bot, monkeypatch):
    bot, _, telegram = charger_bot()
    monkeypatch.setattr(bot, "CODE_ARTISAN", "0042")
    t = time.time()
    for i in range(100):                                    # quelqu'un essaie 0000, 0001, 0002...
        bot.traiter(msg(66, f"/artisan {i:04d}", date=t + i))
    assert not bot.FICHIER_ARTISAN.exists(), "code trouvé en essayant toutes les combinaisons"
    assert len(textes(telegram, 66)) <= 6                   # et le bot ne répond pas à chaque essai
    bot.traiter(msg(5, "/artisan 0042", date=t + 101))      # l'artisan, lui, n'est pas gêné
    assert bot.artisan() == 5
    bot.traiter(msg(66, "/artisan 0042", date=t + 3800))    # une heure plus tard, nouvel essai permis
    assert bot.artisan() == 66
