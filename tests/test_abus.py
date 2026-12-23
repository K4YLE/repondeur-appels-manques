"""Garde-fous du bot : code /artisan, limites d'usage, secrets dans le journal. Tout est hors ligne."""

import json
import time

CODE = "Chaudiere-Bleue-4821"
CONFIG = {"entreprise": "Test", "metier": "plombier", "prenom_artisan": "Paul", "zone": "Troyes",
          "modele_ia": ["faux-modele"]}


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


# ---------------------------------------------------------------- secrets dans le journal

def test_aucun_secret_dans_le_journal(charger_bot, monkeypatch):
    monkeypatch.setenv("ARTISAN_CODE", CODE)
    bot, gemini, _ = charger_bot()
    bot.traiter(msg(5, f"artisan {CODE}"))                  # la barre oblique oubliée : le message part en conversation
    bot.journal("échec https://api.telegram.org/bot123456:FAUX-JETON-DE-TEST-0000000000000000/getMe?key=fausse-cle-de-test")
    contenu = bot.JOURNAL.read_text(encoding="utf-8")
    assert "client : 'artisan ***'" in contenu
    for secret in (CODE, "FAUX-JETON", "fausse-cle-de-test"):
        assert secret not in contenu, secret


# ---------------------------------------------------------------- limites d'usage : le client normal

def test_client_qui_ecrit_vite_n_est_pas_bloque_pour_de_bon(charger_bot):
    """Un message toutes les 8 secondes pendant 4 minutes : au plus un message sur quatre peut être refusé."""
    bot, gemini, telegram = charger_bot({**CONFIG, "max_messages_par_conversation": 1000})
    t = 1_800_000_000
    for i in range(30):
        bot.traiter(msg(42, f"message {i}", date=t + 8 * i))
    assert len(gemini.appels) >= 22, f"{len(gemini.appels)} messages traités sur 30"
    refus = [x for x in textes(telegram, 42) if "Renvoyez-le" in x]
    assert 1 <= len(refus) <= 4                             # prévenu à chaque minute de blocage, pas à chaque message


def test_messages_recus_pendant_une_pause_du_bot(charger_bot):
    """Huit messages écrits en dix minutes et lus d'un coup (bot relancé, IA lente) : aucun n'est refusé."""
    bot, gemini, _ = charger_bot(CONFIG)
    for i in range(8):
        bot.traiter(msg(42, f"message {i}", date=1_800_000_000 + 75 * i))
    assert len(gemini.appels) == 8


def test_album_de_photos_jamais_perdu(charger_bot):
    bot, _, _ = charger_bot(CONFIG)
    bot.traiter(msg(42, "/start", date=1_800_000_000))
    for i in range(10):                                     # un album Telegram = un message par photo, au même instant
        bot.traiter(msg(42, date=1_800_000_001, photo=[{"file_id": f"photo{i}"}]))
    assert bot.conversations[42]["photos"] == [f"photo{i}" for i in range(10)]


def test_limite_de_conversation_l_artisan_est_prevenu(charger_bot):
    """À la limite, le client lit « Paul vous rappellera » : l'artisan doit donc recevoir ses messages."""
    bot, gemini, telegram = charger_bot({**CONFIG, "max_messages_par_conversation": 3})
    bot.FICHIER_ARTISAN.write_text('{"chat_id": 5}', encoding="utf-8")
    t = 1_800_000_000
    for i, texte in enumerate(["Mme Durand", "fuite sous évier", "12 rue des Lilas à Troyes", "vous êtes là ?", "demain matin"]):
        bot.traiter(msg(42, texte, date=t + 60 * i))
    assert len(gemini.appels) == 3                          # pas d'appel à l'IA au-delà de la limite
    recu = "\n".join(textes(telegram, 5))
    for morceau in ("Mme Durand", "fuite sous évier", "12 rue des Lilas à Troyes", "vous êtes là ?", "demain matin"):
        assert morceau in recu, f"l'artisan n'a pas reçu : {morceau}"
    assert "Paul vous rappellera" in "\n".join(textes(telegram, 42))


def test_nouveau_ne_remet_pas_les_compteurs_a_zero(charger_bot):
    """/nouveau efface la conversation, donc la limite par conversation : il faut aussi une limite par jour."""
    bot, gemini, telegram = charger_bot({**CONFIG, "max_messages_par_conversation": 10, "max_messages_par_jour": 25})
    t = 1_800_000_000
    for i in range(200):
        bot.traiter(msg(66, "/nouveau" if i % 5 == 0 else f"message {i}", date=t + 20 * i))
    assert len(gemini.appels) <= 25, f"{len(gemini.appels)} appels payants"
    assert sum("pour aujourd'hui" in x for x in textes(telegram, 66)) == 1
    appels = len(gemini.appels)
    bot.traiter(msg(66, "/nouveau", date=t + 90_000))       # le lendemain, tout repart
    bot.traiter(msg(66, "bonjour", date=t + 90_001))
    bot.traiter(msg(42, "bonjour", date=t + 300))           # et un autre client n'est jamais gêné
    assert len(gemini.appels) == appels + 2
