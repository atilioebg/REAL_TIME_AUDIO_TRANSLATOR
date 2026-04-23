"""
main.py
=======
Ponto de entrada do middleware de tradução simultânea.

Funcionalidades:
  - Carrega a API Key do Gemini do arquivo .env
  - Exibe lista de dispositivos de áudio disponíveis
  - Permite configurar microfone e saída via variáveis de ambiente ou interativamente
  - Liga o MeetingTranslator com as configurações selecionadas
  - Modo debug do VAD ativável via variável de ambiente DEBUG_VAD=1

Uso rápido:
  1. Copie .env.example para .env e preencha GEMINI_API_KEY.
  2. (Opcional) Configure MIC_NAME e CABLE_NAME no .env.
  3. Execute: python main.py

Variáveis de ambiente (.env):
  GEMINI_API_KEY  : [OBRIGATÓRIO] Sua chave de API do Google AI Studio.
  MIC_NAME        : Trecho do nome do microfone físico (ex: "Headset", "Realtek").
                    Se vazio, usa o microfone padrão do sistema.
  CABLE_NAME      : Trecho do nome do cabo virtual (ex: "CABLE Input").
                    Padrão: "CABLE Input"
  HANGTIME_S      : Segundos de silêncio antes de fechar o turno. Padrão: 2.5
  DEBUG_VAD       : Se "1", imprime estado do VAD em tempo real no terminal.
"""

import asyncio
import logging
import os
import signal
import sys

from dotenv import load_dotenv

from src.translator.audio_utils import list_devices
from src.translator.translator_core import MeetingTranslator

# ──────────────────────────────────────────────
#  Configuração de Logging
# ──────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)


def _print_banner() -> None:
    print("""
+------------------------------------------------------+
|   Real-Time Audio Translator  |  PT-BR -> EN         |
|   Powered by Gemini Live API                         |
+------------------------------------------------------+
""")


def _load_config() -> dict:
    """Carrega configurações do .env e variáveis de ambiente."""
    load_dotenv()

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        logger.error(
            "GEMINI_API_KEY não encontrada. "
            "Crie um arquivo .env com GEMINI_API_KEY=sua_chave_aqui"
        )
        sys.exit(1)

    return {
        "api_key": api_key,
        "mic_name": os.getenv("MIC_NAME", "").strip() or None,
        "cable_name": os.getenv("CABLE_NAME", "CABLE Input").strip(),
        "hangtime_s": float(os.getenv("HANGTIME_S", "2.5")),
        "debug_vad": os.getenv("DEBUG_VAD", "0").strip() == "1",
    }


async def _run(config: dict) -> None:
    """Cria e inicia o MeetingTranslator."""
    translator = MeetingTranslator(
        api_key=config["api_key"],
        mic_name=config["mic_name"],
        cable_name=config["cable_name"],
        hangtime_s=config["hangtime_s"],
        debug_vad=config["debug_vad"],
    )

    # Intercepta Ctrl+C para encerrar graciosamente
    loop = asyncio.get_running_loop()

    def _shutdown():
        logger.info("Encerrando (Ctrl+C)...")
        for task in asyncio.all_tasks(loop):
            task.cancel()

    if sys.platform != "win32":
        loop.add_signal_handler(signal.SIGINT, _shutdown)
        loop.add_signal_handler(signal.SIGTERM, _shutdown)

    try:
        await translator.start()
    except asyncio.CancelledError:
        pass
    finally:
        await translator.stop()


def main() -> None:
    _print_banner()
    config = _load_config()

    print("Listando dispositivos de áudio disponíveis...\n")
    list_devices()

    if config["debug_vad"]:
        print("[INFO] Modo DEBUG do VAD ativado. Os estados serão impressos em tempo real.\n")

    mic_label = f"'{config['mic_name']}'" if config["mic_name"] else "padrão do sistema"
    cable_label = f"'{config['cable_name']}'"
    print(f"[CONFIG] Microfone : {mic_label}")
    print(f"[CONFIG] Saída     : {cable_label}")
    print(f"[CONFIG] Hang Time : {config['hangtime_s']}s de silêncio para fechar turno\n")

    try:
        asyncio.run(_run(config))
    except KeyboardInterrupt:
        print("\n\n[INFO] Sessão encerrada pelo usuário.")


if __name__ == "__main__":
    main()
