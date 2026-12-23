"""Le bot complet, hors ligne : faux Telegram, faux Gemini, aucun accès réseau."""

import datetime
import json
import os
import time

import pytest

from conftest import Arret


def message(chat_id, texte, update_id):
    return {"update_id": update_id, "message": {"chat": {"id": chat_id}, "text": texte}}


def test_purge_au_demarrage_puis_conversation(charger_bot):
    vieux = (datetime.datetime.now() - datetime.timedelta(days=40)).strftime("%Y-%m-%d %H:%M:%S")
    bot, gemini, telegram = charger_bot(mises_a_jour=[[message(42, "Bonjour", 1)]])
    bot.JOURNAL.write_text(f"{vieux} [7] client : 'Mme Dupont, 3 rue des Lilas'\n", encoding="utf-8")
    with pytest.raises(Arret):
        bot.boucle()
    contenu = bot.JOURNAL.read_text(encoding="utf-8")
    assert "Dupont" not in contenu and "Lilas" not in contenu
    assert "Purge RGPD (conservation 30 jours) : 1 entrée(s) de journal" in contenu
    assert len(gemini.appels) == 1                         # le faux Gemini a répondu au message
    textes = [p["text"] for m, p in telegram.envoyes if m == "sendMessage"]
    assert any("Pouvez-vous me donner votre nom" in t for t in textes)
    assert "pouvez-vous me donner votre commune" in textes[-1].lower()


def test_purge_une_fois_par_jour(charger_bot):
    bot, _, _ = charger_bot()
    t = time.time()
    assert bot.purge_si_besoin(t) is True
    assert bot.purge_si_besoin(t + 3600) is False
    assert bot.purge_si_besoin(t + 23 * 3600) is False
    assert bot.purge_si_besoin(t + 24 * 3600 + 1) is True


def test_conversations_et_compteurs_oublies_en_memoire(charger_bot):
    bot, _, _ = charger_bot()
    t = time.time()
    bot.conversations[1] = {"historique": [], "photos": [], "termine": True, "maj": t - 31 * 86400}
    bot.conversations[2] = {"historique": [], "photos": [], "termine": False, "maj": t - 86400}
    bot.derniers_messages[1].append(t - 7200)
    bot.derniers_messages[2].append(t - 10)
    assert bot.purge_si_besoin(t)
    assert set(bot.conversations) == {2}
    assert set(bot.derniers_messages) == {2}


def test_duree_reglable_dans_config(charger_bot):
    config = {"entreprise": "Test", "metier": "plombier", "prenom_artisan": "Paul", "zone": "Troyes",
              "modele_ia": ["faux-modele"], "conservation_jours": 7}
    bot, _, _ = charger_bot(config)
    recent = (datetime.datetime.now() - datetime.timedelta(days=10)).strftime("%Y-%m-%d %H:%M:%S")
    bot.JOURNAL.write_text(f"{recent} il y a dix jours\n", encoding="utf-8")
    bot.purge_si_besoin()
    contenu = bot.JOURNAL.read_text(encoding="utf-8")
    assert "il y a dix jours" not in contenu and "conservation 7 jours" in contenu


def test_artisan_json_jamais_purge(charger_bot):
    bot, _, _ = charger_bot()
    bot.FICHIER_ARTISAN.write_text('{"chat_id": 5}', encoding="utf-8")
    vieux = time.time() - 400 * 86400
    os.utime(bot.FICHIER_ARTISAN, (vieux, vieux))
    autre = bot.DONNEES / "ancien-export.txt"
    autre.write_text("Dupont", encoding="utf-8")
    os.utime(autre, (vieux, vieux))
    bot.purge_si_besoin()
    assert bot.FICHIER_ARTISAN.exists() and not autre.exists()


def test_erreur_de_purge_ne_tue_pas_le_bot(charger_bot, monkeypatch):
    bot, _, _ = charger_bot()

    def panne(*a, **k):
        raise PermissionError("fichier ouvert dans un autre programme")
    monkeypatch.setattr(bot.purge, "purger_journal", panne)
    t = time.time()
    assert bot.purge_si_besoin(t) is False
    assert "ERREUR purge" in bot.JOURNAL.read_text(encoding="utf-8")
    assert bot.purge_si_besoin(t + 1800) is False          # pas de nouvel essai avant une heure


def test_fichier_bloque_n_empeche_pas_d_oublier_les_conversations(charger_bot, monkeypatch):
    bot, _, _ = charger_bot()
    bot.DONNEES.mkdir(exist_ok=True)

    def panne(*a, **k):
        raise PermissionError("fichier ouvert dans un autre programme")
    monkeypatch.setattr(bot.purge, "purger_dossier", panne)
    t = time.time()
    bot.conversations[1] = {"historique": [], "photos": [], "termine": True, "maj": t - 31 * 86400}
    assert bot.purge_si_besoin(t) is False                 # l'échec est signalé et réessayé une heure plus tard
    assert bot.conversations == {}


def test_reseau_vraiment_bloque():
    import requests
    with pytest.raises(Exception):
        requests.get("https://api.telegram.org", timeout=2)


def test_config_exemple_conservation_30_jours():
    from conftest import RACINE
    assert json.loads((RACINE / "config.example.json").read_text(encoding="utf-8"))["conservation_jours"] == 30


def test_premier_message_annonce_l_intelligence_artificielle(charger_bot):
    """Règlement européen sur l'IA, article 50 : le client le sait dès le premier message, même sans /start."""
    bot, _, telegram = charger_bot(mises_a_jour=[[message(42, "Bonjour", 1)]])
    with pytest.raises(Arret):
        bot.boucle()
    textes = [p["text"] for m, p in telegram.envoyes if m == "sendMessage"]
    assert "intelligence artificielle" in textes[0]
    assert "ne dis jamais que tu es une intelligence artificielle" not in open(bot.__file__, encoding="utf-8").read()
