"""
translator_core.py
==================
Orquestrador principal do middleware de tradução simultânea.

Classe MeetingTranslator:
  - Abre o InputStream do sounddevice (microfone físico).
  - Cada callback de áudio entrega 512 samples int16 ao VADController.
  - O VADController decide se o frame deve ser:
      a) Enviado à API (fala ativa ou hang time).
      b) Ignorado (silêncio além do hang time).
      c) Marcado como fim de turno (END_TURN_SENTINEL → Gemini responde).
  - O GeminiLiveClient envia os frames e recebe áudio traduzido em EN.
  - O OutputStream do sounddevice toca o áudio recebido no CABLE Input (VB-Cable).

Filas assíncronas:
  audio_in_queue  : bytes (frames PCM 16 kHz) ou END_TURN_SENTINEL
  audio_out_queue : bytes (chunks PCM 24 kHz) da resposta do Gemini

Saída de áudio:
  A API retorna PCM a 24.000 Hz. O OutputStream do sounddevice é configurado
  para 24 kHz para evitar resampling e degradação de qualidade.
"""

import asyncio
import logging
import time
from typing import Optional

import numpy as np
import sounddevice as sd

from src.translator.audio_utils import (
    BLOCKSIZE,
    CHANNELS,
    DTYPE,
    SAMPLE_RATE,
    get_input_device,
    get_output_device,
    validate_device,
)
from src.translator.gemini_client import END_TURN_SENTINEL, GeminiLiveClient
from src.translator.vad_engine import VADController

logger = logging.getLogger(__name__)

# 24.000 Hz com bloco de 50ms e continuidade perfeita
OUTPUT_SAMPLE_RATE: int = 24000
OUTPUT_BLOCKSIZE: int = 1200


class MeetingTranslator:
    """
    Gerenciador do ciclo de vida completo da tradução simultânea.

    Uso:
        translator = MeetingTranslator(api_key="...", mic_name="Headset", cable_name="CABLE Input")
        asyncio.run(translator.start())
    """

    def __init__(
        self,
        api_key: str,
        mic_name: Optional[str] = None,
        cable_name: Optional[str] = "CABLE Input",
        hangtime_s: float = 2.5,
        debug_vad: bool = False,
    ) -> None:
        self._api_key = api_key
        self._mic_name = mic_name
        self._cable_name = cable_name
        self._hangtime_s = hangtime_s
        self._debug_vad = debug_vad

        self._audio_in_queue: asyncio.Queue = asyncio.Queue(maxsize=200)
        self._audio_out_queue: asyncio.Queue = asyncio.Queue(maxsize=500)
        self._last_ai_speech_time: float = 0.0
        self._is_ai_playing: bool = False
        self._out_remainder: bytearray = bytearray()

        self._vad = VADController(hangtime_s=hangtime_s)
        self._mic_stream: Optional[sd.InputStream] = None
        self._speaker_stream: Optional[sd.OutputStream] = None
        self._gemini_client: Optional[GeminiLiveClient] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    # ──────────────────────────────────────────────
    #  API Pública
    # ──────────────────────────────────────────────

    async def start(self) -> None:
        """Inicia todos os componentes e mantém o sistema rodando."""
        self._loop = asyncio.get_running_loop()

        # Seleciona dispositivos
        mic_idx = get_input_device(self._mic_name)
        cable_idx = get_output_device(self._cable_name)

        # Valida formato de áudio antes de abrir streams
        if not validate_device(mic_idx, "input"):
            raise RuntimeError(f"Microfone [{mic_idx}] não suporta o formato de áudio configurado.")
        if not validate_device(cable_idx, "output"):
            raise RuntimeError(f"Saída [{cable_idx}] não suporta o formato de áudio configurado.")

        # Instância o cliente Gemini
        self._gemini_client = GeminiLiveClient(
            api_key=self._api_key,
            audio_in_queue=self._audio_in_queue,
            audio_out_queue=self._audio_out_queue,
        )

        logger.info("[TRANSLATOR] Sistema iniciado. Pressione Ctrl+C para parar.")
        print("\n[TRANSLATOR] [MIC]  Tradução simultânea ativa. Fale em Português. Ctrl+C para parar.\n")

        # Abre streams de áudio
        self._mic_stream = sd.InputStream(
            device=mic_idx,
            channels=CHANNELS,
            samplerate=SAMPLE_RATE,
            dtype=DTYPE,
            blocksize=BLOCKSIZE,
            callback=self._mic_callback,
        )
        self._speaker_stream = sd.OutputStream(
            device=cable_idx,
            channels=CHANNELS,
            samplerate=OUTPUT_SAMPLE_RATE,
            dtype=DTYPE,
            blocksize=OUTPUT_BLOCKSIZE,
            callback=self._speaker_callback,
        )

        try:
            self._mic_stream.start()
            self._speaker_stream.start()
            await self._gemini_client.run()  # Bloqueia com reconexão automática
        except asyncio.CancelledError:
            pass
        finally:
            await self.stop()

    async def stop(self) -> None:
        """Encerra todos os recursos de forma limpa."""
        logger.info("[TRANSLATOR] Encerrando...")
        if self._gemini_client:
            await self._gemini_client.stop()
        if self._mic_stream and self._mic_stream.active:
            self._mic_stream.stop()
            self._mic_stream.close()
        if self._speaker_stream and self._speaker_stream.active:
            self._speaker_stream.stop()
            self._speaker_stream.close()
        logger.info("[TRANSLATOR] Encerrado com sucesso.")

    # ──────────────────────────────────────────────
    #  Callbacks de Áudio (chamados em thread separada pelo sounddevice)
    # ──────────────────────────────────────────────

    def _mic_callback(
        self,
        indata: np.ndarray,
        frames: int,
        time_info,
        status: sd.CallbackFlags,
    ) -> None:
        """
        Callback do microfone — executa na thread de áudio do sounddevice.

        Não bloqueia: coloca os frames na fila asyncio via call_soon_threadsafe.
        """
        if status:
            logger.warning("[MIC] Status: %s", status)

        # --- SUPRESSÃO DE ECO E INTERRUPÇÃO ---
        # Ignora microfone se o Gemini estiver falando OU falou há menos de 1 segundo
        if not self._audio_out_queue.empty() or (time.time() - self._last_ai_speech_time < 1.0):
            return
            
        # Processa VAD no frame atual
        pcm_int16 = indata[:, 0].copy()  # Pega canal 0 (mono)
        try:
            result = self._vad.process(pcm_int16)
        except Exception as e:
            print(f"\n[ERROR VAD] Erro crítico no processamento: {e}")
            return

        if self._debug_vad:
            # Calcula o volume RMS para diagnóstico
            rms = np.sqrt(np.mean(pcm_int16.astype(np.float32)**2))
            print(
                f"[VAD] Estado={result['state']:<8} "
                f"Prob={result['probability']:.2f}  "
                f"Vol={rms:>7.1f}  "
                f"Enviar={result['send']}  FimTurno={result['end_turn']}",
                end="\r",
            )

        if result["send"]:
            frame_bytes = pcm_int16.tobytes()
            try:
                self._loop.call_soon_threadsafe(
                    self._audio_in_queue.put_nowait, frame_bytes
                )
            except Exception:
                pass

        if result["end_turn"]:
            try:
                self._loop.call_soon_threadsafe(
                    self._audio_in_queue.put_nowait, END_TURN_SENTINEL
                )
            except Exception:
                pass
            logger.debug("[MIC] Fim de turno detectado (%.1fs de silêncio).", self._vad._hangtime_s)

    def _speaker_callback(
        self,
        outdata: np.ndarray,
        frames: int,
        time_info,
        status: sd.CallbackFlags,
    ) -> None:
        """
        Callback do alto-falante (CABLE Input) — executa na thread de áudio.

        Consome bytes da audio_out_queue e os converte de volta para int16.
        Se a fila estiver vazia, preenche com silêncio (sem pop/click).
        """
        if status:
            logger.warning("[SPEAKER] Status: %s", status)

        needed_bytes = frames * CHANNELS * 2
        collected = bytearray()

        # 1. Usar sobra do callback anterior primeiro
        if self._out_remainder:
            collected.extend(self._out_remainder)
            self._out_remainder.clear()

        # --- JITTER BUFFER COM HISTERESE ---
        # Como os pacotes do Gemini são grandes (~160ms+), esperamos apenas 5
        if not self._is_ai_playing:
            if self._audio_out_queue.qsize() >= 5:
                self._is_ai_playing = True
            else:
                self._out_remainder.extend(collected) # Devolve se ainda estiver bufferizando
                outdata.fill(0)
                return
        
        if self._audio_out_queue.empty() and not collected:
            self._is_ai_playing = False
            outdata.fill(0)
            return

        self._last_ai_speech_time = time.time()

        # 2. Consome da fila até ter o necessário
        while len(collected) < needed_bytes:
            try:
                chunk = self._audio_out_queue.get_nowait()
                collected.extend(chunk)
            except asyncio.QueueEmpty:
                break

        # 3. Entrega o áudio e guarda a sobra
        if len(collected) >= needed_bytes:
            audio_data = collected[:needed_bytes]
            self._out_remainder.extend(collected[needed_bytes:])
            outdata[:] = np.frombuffer(audio_data, dtype=np.int16).reshape(-1, CHANNELS)
        else:
            # Se não conseguiu o suficiente, preenche com o que tem e silêncio
            audio_data = np.frombuffer(collected, dtype=np.int16)
            outdata[:len(audio_data)] = audio_data.reshape(-1, CHANNELS)
            outdata[len(audio_data):].fill(0)
            self._is_ai_playing = False # Esvaziou
