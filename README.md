# Répondeur écrit pour appels manqués

Prototype open source d'un assistant qui écrit à un client après un appel manqué, pour les petits artisans (plombier, électricien, etc.) qui ne peuvent pas décrocher sur un chantier.

*English: a prototype assistant that texts back a customer after a missed call, collects the request step by step, and sends a summary to the tradesperson. Demo channel: Telegram. Uses the Gemini API.*

## Ce que ça fait

1. Le client « a appelé » l'artisan, qui n'a pas répondu.
2. L'assistant lui écrit et pose les questions utiles, une par une : nom, commune, problème, urgence, moment de rappel, photo facultative.
3. Il comprend les messages texte, les photos et les messages vocaux (transcrits par l'IA).
4. À la fin, l'artisan reçoit un résumé clair et peut rappeler en connaissant déjà la demande.
5. Consignes de sécurité intégrées : en cas d'odeur de gaz, le client est invité à sortir et à appeler les secours.

## État du projet

Prototype de démonstration, **pas prêt pour un usage en production**. Il fonctionne sur Telegram uniquement. Le passage au SMS ou à WhatsApp reste à faire. Le code a été écrit avec l'aide d'un assistant IA (Claude Code), relu et testé par l'auteur.

## Installation

Prérequis : Python 3.10 ou plus.

```
pip install -r requirements.txt
```

1. Créez un bot Telegram avec @BotFather et copiez son jeton.
2. Créez une clé d'API Gemini (Google AI Studio).
3. Définissez trois variables d'environnement. **Ne mettez jamais ces clés dans le code ni dans Git.**
   - `TELEGRAM_BOT_TOKEN` : le jeton du bot
   - `GEMINI_API_KEY` : la clé Gemini
   - `ARTISAN_CODE` : un code secret de votre choix (long et difficile à deviner). Il protège la commande `/artisan` : sans lui, n'importe qui trouvant le bot pourrait se déclarer artisan et recevoir les demandes des clients.
4. Copiez `config.example.json` en `config.json` et adaptez l'entreprise, le métier, le prénom de l'artisan et la zone.
5. Lancez `python bot.py`, puis écrivez `/artisan VOTRE_CODE` au bot depuis le compte qui doit recevoir les résumés, et `/start` depuis un autre compte pour simuler un client.

Garde-fous contre l'abus (chaque message coûte un appel à Gemini) : 6 messages par minute, 40 par conversation et 150 par jour et par compte au maximum (réglables dans `config.json` avec `max_messages_par_minute`, `max_messages_par_conversation` et `max_messages_par_jour`), messages vocaux limités à 3 minutes et 5 Mo. Au-delà de la limite par conversation, l'artisan reçoit les messages du client tels quels. `/artisan` accepte 5 codes faux par heure et par compte. Fixez aussi un plafond de dépense dans Google AI Studio : ces limites sont par compte Telegram, pas globales.

## Données personnelles

Un vrai usage collecte des données de clients (nom, adresse, photos). En France, cela relève du RGPD : information des clients, durée de conservation, hébergement des données. Les journaux sont écrits dans `donnees/`, dossier exclu de Git. Ne publiez jamais ces journaux.

### Durée de conservation et purge automatique

Le bot efface tout seul les données trop anciennes, **au démarrage puis une fois par jour** (toutes les 24 heures tant qu'il tourne) :

- les entrées du journal `donnees/bot-journal.txt` plus anciennes que la durée choisie (un résumé écrit sur plusieurs lignes part en entier) ;
- les autres fichiers du dossier `donnees/` non modifiés depuis cette durée, **sauf** `artisan.json` (qui dit seulement à quel compte envoyer les résumés) ;
- les conversations gardées en mémoire, sans message depuis cette durée.

Réglage dans `config.json` : `"conservation_jours": 30` (30 jours par défaut, aussi si la valeur est absente ou invalide). Chaque purge écrit une ligne dans le journal, par exemple `Purge RGPD (conservation 30 jours) : 12 entrée(s) de journal, 0 fichier(s) et 1 conversation(s) supprimés.` Si le journal est ouvert dans un autre programme, la purge réessaie une heure plus tard, sans arrêter le bot.

La purge ne touche que les fichiers du serveur. Les messages restent aussi dans Telegram (chez le client et chez l'artisan) : l'artisan peut activer la suppression automatique des messages dans les réglages du chat Telegram.

## Tests

Les tests tournent hors ligne : Telegram et Gemini sont simulés et tout accès réseau est bloqué.

```
pip install pytest
python -m pytest tests
```

## Pistes pour contribuer

- canal SMS ou WhatsApp en plus de Telegram ;
- tests automatiques des conversations (la purge des données est déjà testée) ;
- traduction des consignes et de l'interface ;
- configuration par métier (électricien, chauffagiste, couvreur) ;
- meilleur suivi des conversations (stockage chiffré).

Les issues et les pull requests sont les bienvenues.

## Licence

MIT, voir le fichier LICENSE.
