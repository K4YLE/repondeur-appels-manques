"""Purge automatique des données (RGPD) : durée de conservation réglable.

Le bot appelle ce module au démarrage puis une fois par jour. Il ne dépend que de la
bibliothèque standard, pour pouvoir être testé sans Telegram ni IA.

- purger_journal       : retire du journal les entrées plus anciennes que la durée de conservation ;
- purger_dossier       : supprime les autres fichiers du dossier de données devenus trop anciens ;
- purger_conversations : oublie les conversations gardées en mémoire et inactives depuis trop longtemps.
"""

import datetime
import os
import pathlib
import re
import stat
import tempfile
import time

CONSERVATION_PAR_DEFAUT = 30          # jours
UN_JOUR = 24 * 3600                   # secondes
DEBUT_ENTREE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) ")


def duree_conservation(config, journal=None):
    """Durée de conservation en jours, lue dans config["conservation_jours"].
    Absente ou invalide (texte, 0, négative...) : 30 jours, avec un message dans le journal."""
    brut = config.get("conservation_jours", CONSERVATION_PAR_DEFAUT)
    try:
        if isinstance(brut, bool):
            raise ValueError
        jours = int(brut)
        if jours < 1:
            raise ValueError
    except (TypeError, ValueError):
        if journal:
            journal(f"conservation_jours invalide ({brut!r}) : {CONSERVATION_PAR_DEFAUT} jours appliqués.")
        return CONSERVATION_PAR_DEFAUT
    if jours > 365 and journal:
        journal(f"conservation_jours = {jours} : durée longue, à justifier dans le registre RGPD.")
    return jours


def _date_entree(ligne, futur):
    """Date d'une ligne qui commence par « AAAA-MM-JJ HH:MM:SS », sinon None (ligne de suite).
    Une date impossible ou dans le futur est traitée comme une ligne de suite : un texte de client
    qui ressemble à une date ne doit pas faire garder une entrée pour toujours."""
    m = DEBUT_ENTREE.match(ligne)
    if not m:
        return None
    try:
        date = datetime.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    return None if date > futur else date


def _ecrire_atomique(chemin, texte):
    """Écrit dans un fichier temporaire puis remplace : jamais de journal à moitié écrit."""
    fd, tmp = tempfile.mkstemp(dir=chemin.parent, prefix=chemin.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(texte)
        os.replace(tmp, chemin)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def purger_journal(chemin, jours, maintenant=None):
    """Retire du journal les entrées de plus de `jours` jours. Renvoie le nombre d'entrées retirées.

    Une entrée commence par une date ; les lignes suivantes sans date (résumé sur plusieurs
    lignes, par exemple) font partie de la même entrée et partent avec elle."""
    chemin = pathlib.Path(chemin)
    if not chemin.exists():
        return 0
    maintenant = maintenant or datetime.datetime.now()
    limite = maintenant - datetime.timedelta(days=jours)
    futur = maintenant + datetime.timedelta(days=1)

    entrees = []                                   # [date, [lignes]]
    for ligne in chemin.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True):
        date = _date_entree(ligne, futur)
        if date is not None or not entrees:
            entrees.append([date, [ligne]])
        else:
            entrees[-1][1].append(ligne)
    if not entrees:
        return 0
    if entrees[0][0] is None:                      # lignes de tête sans date : aussi vieilles que la suite
        suivante = next((d for d, _ in entrees if d is not None), None)
        entrees[0][0] = suivante or datetime.datetime.fromtimestamp(chemin.stat().st_mtime)

    retirees = sum(1 for d, _ in entrees if d < limite)
    if retirees:
        _ecrire_atomique(chemin, "".join(l for d, lignes in entrees if d >= limite for l in lignes))
    return retirees


def _est_raccourci(chemin):
    """Vrai pour un lien symbolique ou une jonction Windows : son contenu est ailleurs sur le disque."""
    infos = os.lstat(chemin)
    return stat.S_ISLNK(infos.st_mode) or getattr(infos, "st_reparse_tag", 0) == 0xA0000003   # jonction


def _fichiers(dossier):
    """Fichiers du dossier et de ses vrais sous-dossiers, sans jamais entrer dans un raccourci."""
    trouves = []
    for racine, sous_dossiers, noms in os.walk(dossier):
        sous_dossiers[:] = [n for n in sous_dossiers if not _est_raccourci(os.path.join(racine, n))]
        trouves += [pathlib.Path(racine) / n for n in noms]
    return sorted(trouves)


def purger_dossier(dossier, jours, garder=(), maintenant=None):
    """Supprime les fichiers du dossier (et de ses sous-dossiers) non modifiés depuis plus de
    `jours` jours, sauf ceux dont le nom est dans `garder`. Ne suit jamais un raccourci de dossier :
    rien n'est effacé ailleurs. Un fichier bloqué n'empêche pas d'effacer les autres : il est signalé
    à la fin par une erreur. Renvoie la liste des fichiers supprimés."""
    dossier = pathlib.Path(dossier)
    if not dossier.is_dir():
        return []
    maintenant = maintenant or datetime.datetime.now()
    limite = maintenant.timestamp() - jours * UN_JOUR
    supprimes, bloques = [], []
    for f in _fichiers(dossier):
        try:
            if f.name in garder or f.lstat().st_mtime >= limite:
                continue
            try:
                f.unlink()
            except PermissionError:                # fichier en lecture seule : on lève l'attribut et on réessaie
                if _est_raccourci(f):
                    raise                          # chmod toucherait le fichier visé, ailleurs
                os.chmod(f, stat.S_IWRITE)
                f.unlink()
            supprimes.append(str(f.relative_to(dossier)))
        except OSError as e:
            bloques.append(f"{f.relative_to(dossier)} ({e.strerror or e})")
    if bloques:
        raise OSError(f"{len(supprimes)} fichier(s) effacé(s), {len(bloques)} impossible(s) à effacer : {', '.join(bloques)}")
    return supprimes


def purger_conversations(conversations, jours, maintenant=None, cle="maj"):
    """Oublie les conversations dont la dernière activité (conv[cle], en secondes) date de plus de
    `jours` jours. Une conversation sans date reçoit la date du jour. Renvoie le nombre oublié."""
    maintenant = maintenant if maintenant is not None else time.time()
    limite = maintenant - jours * UN_JOUR
    vieilles = []
    for chat_id, conv in conversations.items():
        if conv.setdefault(cle, maintenant) < limite:
            vieilles.append(chat_id)
    for chat_id in vieilles:
        del conversations[chat_id]
    return len(vieilles)
