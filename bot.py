"""Répondeur écrit après un appel manqué (démo sur Telegram).

Le client « a appelé l'artisan, qui n'a pas répondu ». L'assistant IA lui écrit,
pose les questions utiles une par une, puis envoie un résumé à l'artisan.
Lancement : python bot.py   (arrêt : Ctrl+C)
"""

import os
import sys
import hmac
import json
import time
import datetime
import pathlib
import collections
import requests
from google import genai
from google.genai import types

import purge

ICI = pathlib.Path(__file__).parent
DONNEES = ICI / "donnees"
DONNEES.mkdir(exist_ok=True)
JOURNAL = DONNEES / "bot-journal.txt"
FICHIER_ARTISAN = DONNEES / "artisan.json"

fichier_config = ICI / "config.json"
if not fichier_config.exists():
    fichier_config = ICI / "config.example.json"
CONFIG = json.loads(fichier_config.read_text(encoding="utf-8"))

JETON = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
if not JETON or not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
    sys.exit("Définissez TELEGRAM_BOT_TOKEN et GEMINI_API_KEY (variables d'environnement). Voir le README.")
API = f"https://api.telegram.org/bot{JETON}"
FICHIERS = f"https://api.telegram.org/file/bot{JETON}"

ia = genai.Client(http_options=types.HttpOptions(timeout=12000))

# Code secret à donner avec /artisan <code> pour devenir le destinataire des résumés.
# Sans ce code, n'importe qui ayant trouvé le bot pourrait se déclarer artisan et recevoir
# les noms, adresses et photos de tous les clients.
CODE_ARTISAN = os.environ.get("ARTISAN_CODE", "").strip()
MAX_CODES_FAUX = 5  # par compte et par heure : au-delà, /artisan est ignoré (sinon un robot essaierait tous les codes)

# Garde-fous contre l'abus (chaque message coûte un appel à l'API Gemini).
MAX_MESSAGES_PAR_MINUTE = int(CONFIG.get("max_messages_par_minute", 6))
MAX_MESSAGES_PAR_CONVERSATION = int(CONFIG.get("max_messages_par_conversation", 40))
MAX_MESSAGES_PAR_JOUR = int(CONFIG.get("max_messages_par_jour", 150))  # par compte : /nouveau ne la remet pas à zéro
MAX_PHOTOS_EN_RAFALE = 20  # par conversation : photos gardées même quand la limite par minute est atteinte
MAX_TAILLE_VOCAL = 5 * 1024 * 1024  # octets
MAX_DUREE_VOCAL = 180  # secondes

conversations = {}
derniers_messages = collections.defaultdict(collections.deque)
codes_faux = collections.defaultdict(collections.deque)
messages_du_jour = {}  # chat -> [jour, nombre de messages pouvant coûter un appel à l'IA]
clients_prevenus = {}  # chat -> heure du dernier « vous écrivez trop vite »
prochaine_purge = 0.0  # 0 = purge au premier passage (démarrage), puis une fois par jour


def masquer(texte):
    texte = str(texte)
    if JETON:
        cache = "***" + JETON[-4:]
        texte = texte.replace(JETON, cache).replace(JETON.replace(":", "%3A"), cache)
    for secret in (CODE_ARTISAN, os.environ.get("GEMINI_API_KEY"), os.environ.get("GOOGLE_API_KEY")):
        if secret and secret.strip():
            texte = texte.replace(secret.strip(), "***")
    return texte


def journal(texte):
    ligne = f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {masquer(texte)}"
    print(ligne)
    with JOURNAL.open("a", encoding="utf-8") as f:
        f.write(ligne + "\n")


def purge_si_besoin(maintenant=None):
    """Purge RGPD au démarrage puis une fois par jour (durée : conservation_jours dans config.json,
    30 jours par défaut) : entrées du journal, autres fichiers de donnees/ (sauf artisan.json),
    conversations gardées en mémoire. Renvoie True si une purge a eu lieu."""
    global prochaine_purge
    maintenant = maintenant if maintenant is not None else time.time()
    if maintenant < prochaine_purge:
        return False
    jours = purge.duree_conservation(CONFIG, journal)
    try:
        entrees = purge.purger_journal(JOURNAL, jours, datetime.datetime.fromtimestamp(maintenant))
        oubliees = purge.purger_conversations(conversations, jours, maintenant)
        for chat_id in [k for k, heure in clients_prevenus.items() if heure < maintenant - 3600]:
            del clients_prevenus[chat_id]
        aujourd_hui = datetime.date.fromtimestamp(maintenant).isoformat()
        for chat_id in [k for k, (jour, _) in messages_du_jour.items() if jour < aujourd_hui]:
            del messages_du_jour[chat_id]
        for compteur in (derniers_messages, codes_faux):    # anti-abus : inutiles au-delà d'une heure
            for chat_id in [k for k, f in compteur.items() if not f or f[-1] < maintenant - 3600]:
                del compteur[chat_id]
        # en dernier : un fichier bloqué lève une erreur, le reste est alors déjà purgé
        fichiers = purge.purger_dossier(DONNEES, jours, garder={JOURNAL.name, FICHIER_ARTISAN.name},
                                        maintenant=datetime.datetime.fromtimestamp(maintenant))
    except Exception as e:
        prochaine_purge = maintenant + 3600
        journal(f"ERREUR purge des données : {e} (nouvel essai dans 1 heure)")
        return False
    prochaine_purge = maintenant + purge.UN_JOUR
    journal(f"Purge RGPD (conservation {jours} jours) : {entrees} entrée(s) de journal, "
            f"{len(fichiers)} fichier(s) et {oubliees} conversation(s) supprimés.")
    return True


def consigne():
    c = CONFIG
    return f"""Tu es l'assistant écrit de l'entreprise « {c['entreprise']} » ({c['metier']}, {c['zone']}).
Un client vient d'appeler {c['prenom_artisan']}, l'artisan, qui n'a pas pu décrocher (il est sur un chantier).
Tu lui écris pour recueillir sa demande, afin que {c['prenom_artisan']} le rappelle en sachant déjà tout.

Informations à obtenir, UNE question à la fois, dans un ordre naturel :
1. nom du client ;
2. commune (et adresse si une intervention est probable) ;
3. le problème ou le besoin, en ses mots ;
4. l'urgence (fuite active, plus de chauffage, plus d'eau chaude... ou simple devis) ;
5. le meilleur moment pour être rappelé ;
6. une photo, en proposant clairement que c'est facultatif.
Si le client donne plusieurs informations d'un coup, ne les redemande pas.
Ne confonds jamais les personnes : {c['prenom_artisan']} est l'artisan (appelle-le seulement par ce prénom), le nom donné est celui du client.

Règles de style (beaucoup de clients sont âgés ou peu à l'aise avec le téléphone) :
- français simple, vouvoiement, chaleureux et poli, phrases courtes ;
- 2 à 3 phrases maximum par message, jamais de liste, jamais d'emoji, jamais de lien web ;
- ton premier message a déjà dit que tu es une intelligence artificielle (la loi européenne l'impose) : ne le répète pas à chaque message, mais ne te fais jamais passer pour une personne ; si on te le demande, réponds clairement que tu es une intelligence artificielle et que {c['prenom_artisan']} lira tout ;
- ne donne jamais de prix, de délai garanti ni de diagnostic certain : c'est {c['prenom_artisan']} qui décidera ;
- si le client hésite ou ne comprend pas, reformule plus simplement ;
- odeur de gaz : dire immédiatement de sortir du logement, ne rien allumer et appeler le 0 800 47 33 33 (urgence gaz GRDF) ou le 112 ;
- fuite d'eau importante : conseiller de couper l'arrivée d'eau générale (robinet près du compteur), puis continuer.
- Si le client écrit hors sujet ou te teste (culture générale, calcul, blague...), réagis avec naturel,
  avec un peu d'humour léger, puis ramène-le à sa demande. Exemple : « Ah, ça c'est une colle ! Moi je m'occupe
  surtout de transmettre vos demandes à {c['prenom_artisan']}. Pour revenir à votre appel, ... ».
  N'utilise JAMAIS de formules de robot : « je ne peux pas vous aider », « en tant qu'assistant »,
  « ce n'est pas dans mes capacités », « je ne suis pas en mesure ».

Quand tu as au moins le nom, le problème, l'urgence et le moment de rappel, ET que le client a répondu
à ta proposition de photo (envoi ou refus), termine par un message qui récapitule en une phrase et dit que {c['prenom_artisan']} rappellera au moment indiqué.

Réponds UNIQUEMENT en JSON :
{{"message": "texte à envoyer au client",
  "termine": true ou false,
  "resume": null tant que ce n'est pas terminé, sinon
     {{"nom": "", "commune": "", "adresse": "", "probleme": "", "urgence": "faible|moyenne|forte",
       "rappel": "", "remarques": ""}}}}"""


def telegram(methode, **params):
    try:
        r = requests.post(f"{API}/{methode}", json=params, timeout=40)
        data = r.json()
    except (requests.RequestException, ValueError) as e:
        journal(f"ERREUR Telegram {methode} : {e}")
        return {"ok": False}
    if not data.get("ok"):
        journal(f"ERREUR Telegram {methode} : {data}")
    return data


def envoyer(chat_id, texte):
    telegram("sendMessage", chat_id=chat_id, text=texte)


def telecharger(file_id):
    info = telegram("getFile", file_id=file_id)
    if not info.get("ok"):
        raise RuntimeError("fichier introuvable chez Telegram")
    if info["result"].get("file_size", 0) > MAX_TAILLE_VOCAL:
        raise RuntimeError("fichier trop gros")
    chemin = info["result"]["file_path"]
    r = requests.get(f"{FICHIERS}/{chemin}", timeout=60)
    r.raise_for_status()
    if len(r.content) > MAX_TAILLE_VOCAL:
        raise RuntimeError("fichier trop gros")
    return r.content


def appeler_ia(contenus, json_attendu=True):
    reglage = types.GenerateContentConfig(
        system_instruction=consigne() if json_attendu else None,
        response_mime_type="application/json" if json_attendu else "text/plain",
        temperature=0.4,
    )
    derniere_erreur = None
    for essai in range(3):
        for modele in CONFIG["modele_ia"]:
            try:
                texte = ia.models.generate_content(model=modele, contents=contenus, config=reglage).text
                if not json_attendu:
                    return texte
                objet = json.JSONDecoder().raw_decode(texte[texte.index("{"):])[0]
                if not objet.get("message"):
                    raise ValueError("réponse sans message")
                return json.dumps(objet, ensure_ascii=False)
            except Exception as e:
                derniere_erreur = e
                journal(f"Modèle {modele} indisponible : {e}")
        time.sleep(2)
    raise derniere_erreur


def transcrire(audio):
    return appeler_ia(
        [types.Part.from_bytes(data=audio, mime_type="audio/ogg"),
         "Transcris fidèlement ce message vocal en français. Réponds seulement par la transcription."],
        json_attendu=False,
    ).strip()


def demarrer(chat_id):
    c = CONFIG
    conversations[chat_id] = {"historique": [], "photos": [], "termine": False, "maj": time.time()}
    accueil = (f"Bonjour, ici l'assistant d'intelligence artificielle de l'entreprise {c['entreprise']}. "
               f"{c['prenom_artisan']} n'a pas pu répondre à votre appel, "
               f"il est en intervention. Je prends votre demande par écrit pour qu'il vous rappelle "
               f"en sachant déjà tout. Pouvez-vous me donner votre nom ?")
    conversations[chat_id]["historique"].append({"role": "model", "parts": [{"text": json.dumps(
        {"message": accueil, "termine": False, "resume": None}, ensure_ascii=False)}]})
    envoyer(chat_id, accueil)
    journal(f"[{chat_id}] nouvelle conversation")


def artisan():
    if FICHIER_ARTISAN.exists():
        return json.loads(FICHIER_ARTISAN.read_text(encoding="utf-8"))["chat_id"]
    return None


def complement(chat_id, texte, photo=None):
    conv = conversations[chat_id]
    conv["maj"] = time.time()
    dest = artisan()
    if dest and dest != chat_id:
        envoyer(dest, f"Complément de {conv.get('nom') or 'votre client'} : {texte}")
        if photo:
            telegram("sendPhoto", chat_id=dest, photo=photo)
    envoyer(chat_id, f"Merci, c'est transmis à {CONFIG['prenom_artisan']}.")
    journal(f"[{chat_id}] complément : {texte!r}")


def traiter_texte(chat_id, texte):
    conv = conversations.get(chat_id)
    if conv is None:
        demarrer(chat_id)
        conv = conversations[chat_id]
    if conv["termine"]:
        complement(chat_id, texte)
        return
    conv["maj"] = time.time()
    nb_client = sum(1 for m in conv["historique"] if m["role"] == "user")
    if nb_client >= MAX_MESSAGES_PAR_CONVERSATION:
        conv["historique"].append({"role": "user", "parts": [{"text": texte}]})
        clore_sans_resume(chat_id, conv)
        return
    conv["historique"].append({"role": "user", "parts": [{"text": texte}]})
    try:
        brut = appeler_ia(conv["historique"])
        reponse = json.loads(brut)
    except Exception as e:
        journal(f"[{chat_id}] ERREUR IA : {e}")
        conv["historique"].pop()
        envoyer(chat_id, "Excusez-moi, je n'ai pas bien reçu votre message. Pouvez-vous le renvoyer dans un instant ?")
        return
    conv["historique"].append({"role": "model", "parts": [{"text": brut}]})
    envoyer(chat_id, reponse["message"])
    journal(f"[{chat_id}] client : {texte!r} | assistant : {reponse['message']!r}")
    if reponse.get("termine") and reponse.get("resume"):
        conv["termine"] = True
        conv["nom"] = reponse["resume"].get("nom")
        envoyer_resume(chat_id, reponse["resume"], conv["photos"])


def clore_sans_resume(chat_id, conv):
    """Conversation trop longue : plus d'appel à l'IA, mais l'artisan reçoit les messages du client tels quels
    (on promet au client d'être rappelé). La suite éventuelle part en « complément », sans IA."""
    conv["termine"] = True
    messages = [m["parts"][0]["text"][:300] for m in conv["historique"] if m["role"] == "user"]
    texte = ("NOUVELLE DEMANDE (appel manqué)\nConversation trop longue pour être résumée. Messages du client :\n"
             + "\n".join(f"- {m}" for m in messages))[:12000]
    dest = artisan()
    if dest:
        for i in range(0, len(texte), 4000):  # Telegram : 4096 caractères par message au maximum
            envoyer(dest, texte[i:i + 4000])
        for photo in conv["photos"]:
            telegram("sendPhoto", chat_id=dest, photo=photo)
    envoyer(chat_id, f"Merci, j'ai bien noté vos messages. {CONFIG['prenom_artisan']} vous rappellera directement.")
    journal(f"[{chat_id}] limite de {MAX_MESSAGES_PAR_CONVERSATION} messages atteinte : messages transmis sans résumé, IA arrêtée")


def texte_resume(r, nb_photos):
    lignes = [
        "NOUVELLE DEMANDE (appel manqué)",
        f"Client : {r.get('nom') or '?'}",
        f"Commune : {r.get('commune') or '?'}",
    ]
    if r.get("adresse"):
        lignes.append(f"Adresse : {r['adresse']}")
    lignes += [
        f"Problème : {r.get('probleme') or '?'}",
        f"Urgence : {r.get('urgence') or '?'}",
        f"À rappeler : {r.get('rappel') or '?'}",
        f"Photos : {nb_photos}",
    ]
    if r.get("remarques"):
        lignes.append(f"Remarques : {r['remarques']}")
    return "\n".join(lignes)


def envoyer_resume(chat_id, resume, photos):
    texte = texte_resume(resume, len(photos))
    journal(f"[{chat_id}] RÉSUMÉ\n{texte}")
    destinataires = [artisan()] if artisan() else []
    if CONFIG.get("montrer_resume_au_client") and chat_id not in destinataires:
        envoyer(chat_id, "(Démo) Voici ce que l'artisan reçoit sur son téléphone :")
        destinataires.append(chat_id)
    for dest in destinataires:
        envoyer(dest, texte)
        for photo in photos:
            telegram("sendPhoto", chat_id=dest, photo=photo)


def code_artisan_valide(texte):
    morceaux = texte.split(maxsplit=1)
    donne = morceaux[1].strip() if len(morceaux) > 1 else ""
    return bool(CODE_ARTISAN) and hmac.compare_digest(donne.encode("utf-8"), CODE_ARTISAN.encode("utf-8"))


def trop_de_messages(chat_id, maintenant=None):
    """Vrai si ce chat a déjà MAX_MESSAGES_PAR_MINUTE messages acceptés dans la dernière minute.
    Les messages refusés ne comptent pas : sinon un client qui écrit vite resterait bloqué sans fin."""
    maintenant = maintenant if maintenant is not None else time.time()
    file_attente = derniers_messages[chat_id]
    while file_attente and file_attente[0] <= maintenant - 60:
        file_attente.popleft()
    if len(file_attente) >= MAX_MESSAGES_PAR_MINUTE:
        return True
    file_attente.append(maintenant)
    return False


def trop_pour_aujourd_hui(chat_id, maintenant):
    """Compte un message payant ; vrai au-delà de MAX_MESSAGES_PAR_JOUR (le client est prévenu une fois)."""
    jour = datetime.date.fromtimestamp(maintenant).isoformat()
    compte = messages_du_jour.get(chat_id)
    if compte is None or compte[0] != jour:
        compte = messages_du_jour[chat_id] = [jour, 0]
    compte[1] += 1
    if compte[1] <= MAX_MESSAGES_PAR_JOUR:
        return False
    if compte[1] == MAX_MESSAGES_PAR_JOUR + 1:
        envoyer(chat_id, f"Je ne peux plus lire de messages pour aujourd'hui. En cas d'urgence, rappelez {CONFIG['prenom_artisan']}.")
    journal(f"[{chat_id}] message ignoré (plus de {MAX_MESSAGES_PAR_JOUR} messages aujourd'hui)")
    return True


def refuser_rafale(chat_id, message, maintenant):
    """Trop de messages en une minute : pas d'appel à l'IA, mais rien n'est perdu en silence. Les photos
    (un album arrive en un message par photo) sont gardées ; pour un texte, le client est prévenu."""
    conv = conversations.get(chat_id)
    if "photo" in message and conv and len(conv["photos"]) < MAX_PHOTOS_EN_RAFALE:
        photo = message["photo"][-1]["file_id"]
        conv["photos"].append(photo)
        if conv["termine"]:
            complement(chat_id, message.get("caption") or "(photo)", photo)
        journal(f"[{chat_id}] photo gardée sans appel à l'IA (trop de messages en une minute)")
        return
    if maintenant - clients_prevenus.get(chat_id, 0) >= 60:
        clients_prevenus[chat_id] = maintenant
        envoyer(chat_id, "Vous écrivez plus vite que je ne peux lire : votre dernier message n'est pas passé. "
                         "Renvoyez-le dans une minute, s'il vous plaît.")
    journal(f"[{chat_id}] message ignoré (trop de messages en une minute)")


def traiter(message):
    chat_id = message["chat"]["id"]
    texte = message.get("text", "")
    if texte.startswith("/artisan"):
        essais, maintenant = codes_faux[chat_id], message.get("date") or time.time()
        while essais and essais[0] < maintenant - 3600:
            essais.popleft()
        if len(essais) >= MAX_CODES_FAUX:
            return  # déjà prévenu ; rien n'est écrit, pour ne pas remplir le journal
        if not CODE_ARTISAN:
            envoyer(chat_id, "Commande désactivée : la variable ARTISAN_CODE n'est pas définie sur le serveur.")
            journal(f"[{chat_id}] /artisan refusé (ARTISAN_CODE absent)")
            return
        if not code_artisan_valide(texte):
            essais.append(maintenant)
            fin = len(essais) >= MAX_CODES_FAUX
            envoyer(chat_id, "Code incorrect." + (" Trop d'essais : réessayez dans une heure." if fin else ""))
            journal(f"[{chat_id}] /artisan refusé (code incorrect)" + (" : bloqué une heure" if fin else ""))
            return
        FICHIER_ARTISAN.write_text(json.dumps({"chat_id": chat_id}), encoding="utf-8")
        envoyer(chat_id, "Ce compte recevra désormais les résumés des demandes.")
        journal(f"Artisan enregistré : {chat_id}")
        return
    # heure d'envoi donnée par Telegram, pas celle du traitement : des messages espacés mais lus d'un coup
    # (bot relancé, IA lente) ne sont pas une rafale
    heure = message.get("date") or time.time()
    if trop_de_messages(chat_id, heure):
        refuser_rafale(chat_id, message, heure)
        return
    if texte.startswith("/start") or texte.startswith("/nouveau"):
        demarrer(chat_id)
        return
    conv = conversations.get(chat_id)
    vocal = "voice" in message or "audio" in message
    sans_ia = conv is not None and conv["termine"] and not vocal  # complément simplement transmis à l'artisan
    if not sans_ia and trop_pour_aujourd_hui(chat_id, heure):
        return
    if "photo" in message:
        if conv is None:
            demarrer(chat_id)
            conv = conversations[chat_id]
        photo = message["photo"][-1]["file_id"]
        legende = message.get("caption", "")
        if conv["termine"]:
            complement(chat_id, legende or "(photo)", photo)
            return
        conv["photos"].append(photo)
        traiter_texte(chat_id, f"[Le client a envoyé une photo] {legende}".strip())
        return
    if vocal:
        media = message.get("voice") or message.get("audio")
        fichier = media["file_id"]
        if media.get("duration", 0) > MAX_DUREE_VOCAL or media.get("file_size", 0) > MAX_TAILLE_VOCAL:
            envoyer(chat_id, "Votre message vocal est un peu long pour moi. Pouvez-vous l'écrire, ou le raccourcir ?")
            journal(f"[{chat_id}] vocal refusé (trop long ou trop gros)")
            return
        try:
            transcription = transcrire(telecharger(fichier))
        except Exception as e:
            journal(f"[{chat_id}] ERREUR vocal : {e}")
            envoyer(chat_id, "Je n'ai pas réussi à écouter votre message vocal. Pouvez-vous l'écrire ?")
            return
        traiter_texte(chat_id, f"[Message vocal transcrit] {transcription}")
        return
    if texte:
        traiter_texte(chat_id, texte)


def boucle():
    journal("Bot démarré")
    if CODE_ARTISAN and len(CODE_ARTISAN) < 10:
        journal("ATTENTION : ARTISAN_CODE est court, donc facile à deviner. Prenez au moins 10 caractères.")
    purge_si_besoin()
    decalage = 0
    while True:
        try:
            purge_si_besoin()
            r = requests.get(f"{API}/getUpdates", params={"timeout": 30, "offset": decalage}, timeout=40).json()
            for maj in r.get("result", []):
                decalage = maj["update_id"] + 1
                if "message" in maj:
                    try:
                        traiter(maj["message"])
                    except Exception as e:
                        journal(f"ERREUR traitement : {e}")
        except (requests.RequestException, ValueError) as e:
            journal(f"Réseau : {e}")
            time.sleep(5)
        except Exception as e:  # ne jamais laisser le bot mourir sur une réponse inattendue
            journal(f"ERREUR boucle : {e!r}")
            time.sleep(5)


if __name__ == "__main__":
    boucle()
