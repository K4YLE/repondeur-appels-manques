"""Outils communs aux tests : réseau bloqué, faux Gemini, faux Telegram, bot chargé dans un dossier temporaire."""

import importlib.util
import json
import pathlib
import shutil
import socket
import sys
import types

import pytest

RACINE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))


@pytest.fixture(autouse=True)
def pas_de_reseau(monkeypatch):
    """Aucun test ne doit sortir sur internet (ni Telegram, ni Gemini)."""
    def interdit(*args, **kwargs):
        raise RuntimeError("accès réseau interdit pendant les tests")
    monkeypatch.setattr(socket.socket, "connect", interdit)
    monkeypatch.setattr(socket.socket, "connect_ex", interdit)
    monkeypatch.setattr(socket, "create_connection", interdit)
    monkeypatch.setattr(socket, "getaddrinfo", interdit)


class Arret(BaseException):
    """Lancée par le faux Telegram pour sortir de la boucle infinie du bot."""


class FauxGemini:
    """Remplace google.genai : renvoie des réponses JSON préparées, sans appel réseau."""

    def __init__(self):
        self.reponses = []
        self.appels = []
        fabrique = self

        class Modeles:
            def generate_content(self, model, contents, config):
                fabrique.appels.append(contents)
                texte = fabrique.reponses.pop(0) if fabrique.reponses else json.dumps(
                    {"message": "Merci, pouvez-vous me donner votre commune ?", "termine": False, "resume": None})
                return types.SimpleNamespace(text=texte)

        class Client:
            def __init__(self, *args, **kwargs):
                self.models = Modeles()

        genai = types.ModuleType("google.genai")
        genai.Client = Client
        t = types.ModuleType("google.genai.types")
        t.HttpOptions = lambda **kw: kw
        t.GenerateContentConfig = lambda **kw: kw
        t.Part = types.SimpleNamespace(from_bytes=lambda **kw: kw)
        genai.types = t
        google = types.ModuleType("google")
        google.genai = genai
        self.modules = {"google": google, "google.genai": genai, "google.genai.types": t}


class FauxTelegram:
    """Remplace requests.post / requests.get : note les messages envoyés et sert des mises à jour."""

    def __init__(self, mises_a_jour=()):
        self.envoyes = []
        self.mises_a_jour = list(mises_a_jour)

    def post(self, url, json=None, timeout=None):
        self.envoyes.append((url.rsplit("/", 1)[-1], json))
        return types.SimpleNamespace(json=lambda: {"ok": True, "result": {}})

    def get(self, url, params=None, timeout=None):
        if not self.mises_a_jour:
            raise Arret()
        lot = self.mises_a_jour.pop(0)
        return types.SimpleNamespace(json=lambda: {"ok": True, "result": lot})


@pytest.fixture
def charger_bot(tmp_path, monkeypatch):
    """Copie le bot dans un dossier temporaire et l'importe avec de faux secrets, un faux Gemini
    et un faux Telegram. Renvoie une fonction (config) -> (module bot, faux gemini, faux telegram)."""

    def charger(config=None, mises_a_jour=()):
        for nom in ("bot.py", "purge.py", "config.example.json"):
            shutil.copy(RACINE / nom, tmp_path / nom)
        if config is not None:
            (tmp_path / "config.json").write_text(json.dumps(config), encoding="utf-8")
        monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:FAUX-JETON-DE-TEST-0000000000000000")
        monkeypatch.setenv("GEMINI_API_KEY", "fausse-cle-de-test")
        gemini = FauxGemini()
        for nom, module in gemini.modules.items():
            monkeypatch.setitem(sys.modules, nom, module)
        monkeypatch.syspath_prepend(str(tmp_path))
        monkeypatch.delitem(sys.modules, "purge", raising=False)
        spec = importlib.util.spec_from_file_location("bot_sous_test", tmp_path / "bot.py")
        bot = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bot)
        telegram = FauxTelegram(mises_a_jour)
        monkeypatch.setattr(bot.requests, "post", telegram.post)
        monkeypatch.setattr(bot.requests, "get", telegram.get)
        monkeypatch.setattr(bot.time, "sleep", lambda s: None)
        return bot, gemini, telegram

    return charger
