"""Tests du module purge (sans Telegram ni IA)."""

import datetime
import os
import subprocess
import sys

import pytest

import purge

MAINTENANT = datetime.datetime(2026, 12, 23, 12, 0, 0)


def horodatage(jours_avant):
    return (MAINTENANT - datetime.timedelta(days=jours_avant)).strftime("%Y-%m-%d %H:%M:%S")


def test_duree_par_defaut_et_valeurs_invalides():
    messages = []
    assert purge.duree_conservation({}) == 30
    assert purge.duree_conservation({"conservation_jours": 7}) == 7
    assert purge.duree_conservation({"conservation_jours": "14"}) == 14
    for mauvaise in ("abc", 0, -5, None, True, [30]):
        assert purge.duree_conservation({"conservation_jours": mauvaise}, messages.append) == 30
    assert len(messages) == 6 and "invalide" in messages[0]


def test_duree_longue_signalee():
    messages = []
    assert purge.duree_conservation({"conservation_jours": 400}, messages.append) == 400
    assert "registre" in messages[0]


def test_journal_entrees_anciennes_retirees_avec_leurs_lignes_de_suite(tmp_path):
    journal = tmp_path / "bot-journal.txt"
    journal.write_text(
        f"{horodatage(45)} [111] RÉSUMÉ\nNOUVELLE DEMANDE (appel manqué)\nClient : Dupont\nAdresse : 3 rue X\n"
        f"{horodatage(31)} [111] client : 'fuite sous évier'\n"
        f"{horodatage(29)} [222] client : 'devis chaudière'\n"
        f"{horodatage(1)} [333] RÉSUMÉ\nClient : Durand\n",
        encoding="utf-8")
    assert purge.purger_journal(journal, 30, MAINTENANT) == 2
    reste = journal.read_text(encoding="utf-8")
    assert "Dupont" not in reste and "3 rue X" not in reste and "fuite" not in reste
    assert "devis chaudière" in reste and "Client : Durand" in reste
    assert reste.startswith(horodatage(29))


def test_journal_sans_entree_ancienne_non_reecrit(tmp_path):
    journal = tmp_path / "bot-journal.txt"
    journal.write_text(f"{horodatage(2)} Bot démarré\n", encoding="utf-8")
    os.utime(journal, (1_000_000_000, 1_000_000_000))
    assert purge.purger_journal(journal, 30, MAINTENANT) == 0
    assert journal.stat().st_mtime == 1_000_000_000


def test_journal_absent_ou_vide(tmp_path):
    assert purge.purger_journal(tmp_path / "absent.txt", 30, MAINTENANT) == 0
    vide = tmp_path / "vide.txt"
    vide.write_text("", encoding="utf-8")
    assert purge.purger_journal(vide, 30, MAINTENANT) == 0


def test_lignes_de_tete_sans_date_suivent_la_premiere_entree(tmp_path):
    journal = tmp_path / "bot-journal.txt"
    journal.write_text(f"ligne orpheline Martin\n{horodatage(40)} ancien\n{horodatage(3)} récent\n",
                       encoding="utf-8")
    assert purge.purger_journal(journal, 30, MAINTENANT) == 2
    assert journal.read_text(encoding="utf-8") == f"{horodatage(3)} récent\n"


def test_date_future_ou_impossible_reste_dans_l_entree_precedente(tmp_path):
    """Un texte de client qui commence par une date ne doit pas faire garder l'entrée pour toujours."""
    journal = tmp_path / "bot-journal.txt"
    journal.write_text(
        f"{horodatage(40)} [111] RÉSUMÉ\n2099-01-01 10:00:00 remarque du client\n"
        f"2026-13-45 10:00:00 date impossible\n{horodatage(2)} récent\n",
        encoding="utf-8")
    assert purge.purger_journal(journal, 30, MAINTENANT) == 1
    assert journal.read_text(encoding="utf-8") == f"{horodatage(2)} récent\n"


def test_duree_reglable(tmp_path):
    journal = tmp_path / "bot-journal.txt"
    journal.write_text(f"{horodatage(10)} a\n{horodatage(5)} b\n", encoding="utf-8")
    assert purge.purger_journal(journal, 7, MAINTENANT) == 1
    assert journal.read_text(encoding="utf-8") == f"{horodatage(5)} b\n"


def test_dossier_fichiers_anciens_supprimes_sauf_proteges(tmp_path):
    vieux = (MAINTENANT - datetime.timedelta(days=40)).timestamp()
    for nom in ("artisan.json", "bot-journal.txt", "export-ancien.csv", "sous/photo.jpg", "recent.txt"):
        f = tmp_path / nom
        f.parent.mkdir(exist_ok=True)
        f.write_text("x", encoding="utf-8")
        if nom != "recent.txt":
            os.utime(f, (vieux, vieux))
    os.utime(tmp_path / "recent.txt", (MAINTENANT.timestamp(), MAINTENANT.timestamp()))
    supprimes = purge.purger_dossier(tmp_path, 30, garder={"artisan.json", "bot-journal.txt"}, maintenant=MAINTENANT)
    assert sorted(s.replace("\\", "/") for s in supprimes) == ["export-ancien.csv", "sous/photo.jpg"]
    assert (tmp_path / "artisan.json").exists() and (tmp_path / "bot-journal.txt").exists()
    assert (tmp_path / "recent.txt").exists()


def vieux_fichier(chemin):
    chemin.write_text("x", encoding="utf-8")
    vieux = (MAINTENANT - datetime.timedelta(days=400)).timestamp()
    os.utime(chemin, (vieux, vieux))
    return chemin


def test_ne_sort_jamais_du_dossier_par_un_raccourci(tmp_path):
    """Un raccourci de dossier (jonction Windows ou lien symbolique) posé dans donnees/ ne doit pas
    faire effacer les fichiers de l'autre dossier."""
    donnees, ailleurs = tmp_path / "donnees", tmp_path / "ailleurs"
    donnees.mkdir()
    ailleurs.mkdir()
    important = vieux_fichier(ailleurs / "important.txt")
    ancien = vieux_fichier(donnees / "ancien.txt")
    if sys.platform == "win32":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(donnees / "raccourci"), str(ailleurs)], check=True, capture_output=True)
    else:
        (donnees / "raccourci").symlink_to(ailleurs, target_is_directory=True)
    assert (donnees / "raccourci" / "important.txt").exists()
    assert purge.purger_dossier(donnees, 30, maintenant=MAINTENANT) == ["ancien.txt"]
    assert important.exists() and not ancien.exists()


def test_lecture_seule_efface_quand_meme(tmp_path):
    fichier = vieux_fichier(tmp_path / "a.txt")
    os.chmod(fichier, 0o444)
    assert purge.purger_dossier(tmp_path, 30, maintenant=MAINTENANT) == ["a.txt"]


def test_un_fichier_bloque_n_empeche_pas_les_autres(tmp_path, monkeypatch):
    """Un fichier ouvert ailleurs est signalé, mais les données suivantes partent quand même."""
    for nom in ("a-bloque.txt", "b.txt", "c.txt"):
        vieux_fichier(tmp_path / nom)
    vrai_unlink = purge.pathlib.Path.unlink

    def unlink(self, *a, **k):
        if self.name == "a-bloque.txt":
            raise PermissionError("fichier ouvert dans un autre programme")
        return vrai_unlink(self, *a, **k)
    monkeypatch.setattr(purge.pathlib.Path, "unlink", unlink)
    with pytest.raises(OSError, match="a-bloque.txt"):
        purge.purger_dossier(tmp_path, 30, maintenant=MAINTENANT)
    assert sorted(f.name for f in tmp_path.iterdir()) == ["a-bloque.txt"]


def test_dossier_absent(tmp_path):
    assert purge.purger_dossier(tmp_path / "absent", 30) == []


def test_conversations_inactives_oubliees():
    t = MAINTENANT.timestamp()
    conversations = {1: {"maj": t - 31 * 86400}, 2: {"maj": t - 2 * 86400}, 3: {}}
    assert purge.purger_conversations(conversations, 30, t) == 1
    assert set(conversations) == {2, 3}
    assert conversations[3]["maj"] == t  # une conversation sans date reçoit la date du jour
