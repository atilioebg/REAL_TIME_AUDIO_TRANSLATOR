"""
gemini_client.py
================
Camada de conectividade com a Gemini Multimodal Live API via WebSockets.

Protocolo:
  1. Conexão inicial via wss:// com autenticação por API key no header.
  2. Mensagem de SETUP configurando:
       - Modelo          : gemini-2.0-flash-live-001
       - Instrução       : Tradutor simultâneo PT-BR → EN
       - Voz             : Aoede (expressiva e clara)
       - Modalidade I/O  : AUDIO ↔ AUDIO
  3. Loop produtor (send_task):
       - Lê frames de `audio_in_queue` (preenchido pelo microfone + VAD).
       - Serializa para base64 + JSON e envia via WebSocket.
       - Ao receber sinal `end_turn`, envia ClientContent com turnComplete=True,
         forçando o Gemini a processar e responder imediatamente.
  4. Loop consumidor (recv_task):
       - Lê mensagens do WebSocket.
       - Extrai chunks de áudio PCM em base64 e os coloca em `audio_out_queue`.
       - Reproduz na ordem de chegada (sem cortar chunks em andamento).
  5. Reconexão automática em caso de queda do WebSocket.

Formato de áudio enviado : PCM int16 / 16.000 Hz / Mono (raw bytes → base64)
Formato de áudio recebido: PCM int16 / 22.050 Hz / Mono (base64 → raw bytes)
  ↑ A API retorna em 22.050 Hz; o sounddevice de saída será configurado para 22.050 Hz.
"""

import asyncio
import base64
import json
import logging
from typing import Optional

import websockets
from websockets.exceptions import ConnectionClosedError, ConnectionClosedOK

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────
#  Configurações da API
# ──────────────────────────────────────────────
GEMINI_MODEL: str = "gemini-3.1-flash-live-preview"
GEMINI_API_VERSION: str = "v1beta"
GEMINI_HOST: str = "generativelanguage.googleapis.com"
GEMINI_VOICE: str = "Charon"
OUTPUT_SAMPLE_RATE: int = 22050

SYSTEM_INSTRUCTION: str = (
    "You are a professional interpreter. "
    "Your sole task is to listen to speech in Brazilian Portuguese and "
    "immediately translate it into fluent, natural, spoken American English. "
    "Do NOT add any commentary, greetings, or filler words. "
    "Translate everything you hear — preserving tone, emphasis, and natural flow. "
    "Speak clearly and at a steady, professional pace."
)

# Sentinel para sinalizar fim de turno na fila interna
END_TURN_SENTINEL = object()

# Intervalo máximo de espera antes de tentar reconectar (segundos)
MAX_RECONNECT_WAIT: float = 30.0


def _build_wss_url(api_key: str) -> str:
    return (
        f"wss://{GEMINI_HOST}/ws/google.ai.generativelanguage."
        f"{GEMINI_API_VERSION}.GenerativeService.BidiGenerateContent"
        f"?key={api_key}"
    )


def _build_setup_message() -> str:
    """Monta a mensagem inicial de SETUP enviada ao conectar na API."""
    setup = {
        "setup": {
            "model": f"models/{GEMINI_MODEL}",
            "system_instruction": {
                "parts": [
                    {
                        "text": "Você é um tradutor simultâneo profissional. Sua tarefa é traduzir o áudio de Português para Inglês de forma precisa. IMPORTANTE: Fale de forma pausada, clara e em uma velocidade de conversação natural e calma. Não atropele as palavras."
                    }
                ]
            },
            "generation_config": {
                "response_modalities": ["AUDIO"],
                "speech_config": {
                    "voice_config": {
                        "prebuilt_voice_config": {"voice_name": GEMINI_VOICE}
                    }
                },
            },
        }
    }
    return json.dumps(setup)


class GeminiLiveClient:
    """
    Cliente WebSocket para a Gemini Multimodal Live API.

    Gerencia o ciclo de vida completo da sessão:
      - Conexão, setup, streaming de áudio, recepção de saída e reconexão.
    """

    def __init__(
        self,
        api_key: str,
        audio_in_queue: asyncio.Queue,
        audio_out_queue: asyncio.Queue,
    ) -> None:
        self._api_key = api_key
        self._audio_in_queue = audio_in_queue    # frames bytes OU END_TURN_SENTINEL
        self._audio_out_queue = audio_out_queue  # chunks bytes para reprodução
        self._ws: Optional[websockets.WebSocketClientProtocol] = None
        self._running = False

    # ──────────────────────────────────────────────
    #  API Pública
    # ──────────────────────────────────────────────

    async def run(self) -> None:
        """Inicia o cliente com reconexão automática em loop."""
        self._running = True
        reconnect_wait = 1.0
        while self._running:
            try:
                await self._connect_and_stream()
                reconnect_wait = 1.0  # Reset após sucesso
            except (ConnectionClosedError, ConnectionClosedOK) as e:
                logger.warning("[GEMINI] WebSocket fechado. Código: %s, Motivo: %s", e.code, e.reason)
                logger.warning("[GEMINI] Reconectando em %.1fs...", reconnect_wait)
            except Exception as exc:  # noqa: BLE001
                logger.error("[GEMINI] Erro inesperado: %s. Reconectando em %.1fs...", exc, reconnect_wait)
            finally:
                if self._running:
                    await asyncio.sleep(reconnect_wait)
                    reconnect_wait = min(reconnect_wait * 2, MAX_RECONNECT_WAIT)

    async def stop(self) -> None:
        """Encerra o cliente graciosamente."""
        self._running = False
        if self._ws:
            await self._ws.close()

    # ──────────────────────────────────────────────
    #  Internos
    # ──────────────────────────────────────────────

    async def _connect_and_stream(self) -> None:
        """Abre a conexão WebSocket e sobe as tasks de send/recv."""
        # Limpa a fila antes de começar para não enviar áudio "velho"
        while not self._audio_in_queue.empty():
            try:
                self._audio_in_queue.get_nowait()
            except asyncio.QueueEmpty:
                break

        url = _build_wss_url(self._api_key)
        logger.info("[GEMINI] Conectando em %s", url.split("?")[0])

        async with websockets.connect(
            url,
            ping_interval=20,
            ping_timeout=20,
            max_size=10 * 1024 * 1024,  # 10 MB — segurança contra respostas grandes
        ) as ws:
            self._ws = ws
            # 1. Envia mensagem de SETUP logo na conexão
            await ws.send(_build_setup_message())
            # Aguarda o SetupComplete da API antes de iniciar o stream
            setup_ack = await ws.recv()
            logger.info("[GEMINI] Setup ACK: %s", setup_ack[:120])

            # 2. Sobe as tasks cooperativas
            send_task = asyncio.create_task(self._send_task(ws))
            recv_task = asyncio.create_task(self._recv_task(ws))
            try:
                await asyncio.gather(send_task, recv_task)
            finally:
                send_task.cancel()
                recv_task.cancel()

    async def _send_task(self, ws: websockets.WebSocketClientProtocol) -> None:
        """
        Produtor: lê frames da fila e os envia ao Gemini.

        - Frames normais : enviados como realtimeInput (áudio em streaming).
        - END_TURN_SENTINEL: dispara clientContent com turnComplete=True.
        """
        chunk_buffer = bytearray()
        while True:
            item = await self._audio_in_queue.get()
            if item is None: break

            if item is END_TURN_SENTINEL:
                if chunk_buffer:
                    audio_b64 = base64.b64encode(chunk_buffer).decode("utf-8")
                    await ws.send(json.dumps({
                        "realtimeInput": {"audio": {"data": audio_b64, "mimeType": "audio/pcm;rate=16000"}}
                    }))
                    chunk_buffer.clear()
                
                # Sinaliza ao Gemini que o turno terminou
                await ws.send(json.dumps({"clientContent": {"turnComplete": True}}))
                logger.debug("[GEMINI][SEND] end_of_turn enviado.")
                continue

            chunk_buffer.extend(item)
            # Envia apenas blocos de 100ms (3200 bytes)
            if len(chunk_buffer) >= 3200:
                audio_b64 = base64.b64encode(chunk_buffer).decode("utf-8")
                await ws.send(json.dumps({
                    "realtimeInput": {"audio": {"data": audio_b64, "mimeType": "audio/pcm;rate=16000"}}
                }))
                chunk_buffer.clear()

    async def _recv_task(self, ws: websockets.WebSocketClientProtocol) -> None:
        """
        Consumidor: lê respostas do Gemini e decodifica áudio de saída.

        Coloca os bytes PCM na audio_out_queue sem jamais esvaziar a fila
        abruptamente — o playback consome na ordem de chegada.
        """
        async for raw_msg in ws:
            try:
                msg = json.loads(raw_msg)
                server_content = msg.get("serverContent", {})
                # Aceita modelTurn (padrão novo) ou modelDraft (padrão antigo/streaming)
                turn_data = server_content.get("modelTurn") or server_content.get("modelDraft")
                
                if turn_data:
                    parts = turn_data.get("parts", [])
                    for part in parts:
                        inline_data = part.get("inlineData", {})
                        if inline_data.get("mimeType", "").startswith("audio/"):
                            raw_bytes = base64.b64decode(inline_data["data"])
                            if raw_bytes:
                                await self._audio_out_queue.put(raw_bytes)
            except json.JSONDecodeError:
                logger.warning("[GEMINI][RECV] Mensagem não-JSON recebida, ignorando.")
                continue
