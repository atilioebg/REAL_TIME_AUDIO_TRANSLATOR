"""
vad_engine.py
=============
Camada de VAD (Voice Activity Detection) local via Silero VAD + ONNX.

Como funciona:
  1. Baixa automaticamente o modelo Silero VAD (silero_vad.onnx) na primeira execução.
  2. Recebe blocos de 512 samples (int16) do microfone a cada ~32 ms.
  3. Normaliza os samples para float32 e os passa pelo modelo ONNX.
  4. O modelo retorna uma probabilidade [0.0 – 1.0] indicando se há fala.
  5. Se probablidade >= SPEECH_THRESHOLD → frame marcado como "fala ativa".
  6. Implementa um "hang time" configurável: só emite sinal de fim de fala
     depois de SILENCE_HANGTIME_S segundos contínuos de silêncio, evitando
     cortes em pausas rápidas (respiração, vírgula, etc.).

Formato esperado:
  - dtype    : int16
  - channels : 1 (Mono)
  - blocksize: 512 samples @ 16 kHz (~32 ms por frame)
"""

import time
import urllib.request
from pathlib import Path

import numpy as np
import onnxruntime as ort

# ──────────────────────────────────────────────
#  Configurações do VAD
# ──────────────────────────────────────────────
SPEECH_THRESHOLD: float = 0.5       # Probabilidade mínima para considerar fala
SILENCE_HANGTIME_S: float = 2.5     # Segundos de silêncio antes de fechar o turno
SAMPLE_RATE: int = 16_000
ONNX_MODEL_PATH: Path = Path(__file__).resolve().parent.parent.parent / "models" / "silero_vad.onnx"
ONNX_MODEL_URL: str = (
    "https://raw.githubusercontent.com/snakers4/silero-vad/master/src/silero_vad/data/silero_vad.onnx"
)


def _download_model() -> None:
    """Baixa o modelo Silero VAD caso ainda não exista localmente."""
    if ONNX_MODEL_PATH.exists():
        return
    print("[VAD] Modelo não encontrado. Baixando silero_vad.onnx...")
    urllib.request.urlretrieve(ONNX_MODEL_URL, ONNX_MODEL_PATH)
    print(f"[VAD] Modelo salvo em: {ONNX_MODEL_PATH.resolve()}")


class SileroVAD:
    """
    Wrapper do Silero VAD via ONNX Runtime.

    Mantém estado interno de contexto e células LSTM entre chamadas,
    reproduzindo o comportamento original do modelo PyTorch.
    """

    def __init__(self) -> None:
        _download_model()
        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        self._session = ort.InferenceSession(
            str(ONNX_MODEL_PATH),
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )
        self._reset_state()

    def _reset_state(self) -> None:
        """Reseta células LSTM e contexto ao início de um novo turno."""
        self._state_tensor = np.zeros((2, 1, 128), dtype=np.float32)

    def predict(self, pcm_int16: np.ndarray) -> float:
        """
        Calcula a probabilidade de fala em um frame de 512 samples (int16).

        Args:
            pcm_int16: Array int16 de 512 amostras (1 canal).

        Returns:
            Probabilidade de fala entre 0.0 e 1.0.
        """
        if pcm_int16 is None or len(pcm_int16) == 0:
            return 0.0

        # 1. Check de Volume (RMS) - Primeira linha de defesa
        rms = np.sqrt(np.mean(pcm_int16.astype(np.float32)**2))
        
        # Se for muito baixo, ignoramos (silêncio)
        if rms < 300:
            return 0.0
            
        # 2. Forçar fala se o volume for alto (Fallback robusto)
        if rms > 200: # Sensibilidade máxima para detectar falas baixas
            return 0.99

        audio_f32 = pcm_int16.astype(np.float32) / 32768.0
        audio_f32 = audio_f32.reshape(1, -1)  # shape: (1, 512)

        feeds = {
            "input": audio_f32,
            "state": self._state_tensor.astype(np.float32),
            "sr": np.array(SAMPLE_RATE, dtype=np.int64),
        }

        # O modelo retorna [output, new_state]
        out_tensors = self._session.run(None, feeds)
        
        # Extrai a probabilidade de forma robusta (independente de ser [[p]] ou [p])
        prob = float(out_tensors[0].flatten()[0])
        
        # Atualiza o estado para o próximo bloco, garantindo a forma (2, 1, 128)
        new_state = out_tensors[1]
        if new_state.shape == (2, 1, 128):
            self._state_tensor = new_state
        else:
            # Se o modelo retornar um shape estranho (comum em versões diferentes), 
            # tentamos extrair os 256 valores fundamentais
            self._state_tensor = new_state.flatten()[:256].reshape(2, 1, 128)
            
        return prob


class VADController:
    """
    Controlador de estados de VAD com hang time.

    Estados:
      SILENCE → aguardando início de fala.
      SPEAKING → fala detectada; frames enviados para a fila da API.
      HANG    → fala parou, mas ainda dentro do período de hang time.
                Se fala recomeçar dentro do hang time, volta a SPEAKING.
                Se o hang time expirar, emite sinal de fim de turno.
    """

    def __init__(self, hangtime_s: float = SILENCE_HANGTIME_S) -> None:
        self._vad = SileroVAD()
        self._hangtime_s = hangtime_s
        self._state: str = "SILENCE"      # SILENCE | SPEAKING | HANG
        self._hang_start: float = 0.0

    def process(self, pcm_int16: np.ndarray) -> dict:
        """
        Processa um frame e retorna o estado atual e a decisão de envio.

        Returns:
            dict com chaves:
              - 'send'      : bool  → True se o frame deve ser enviado à API.
              - 'end_turn'  : bool  → True se o turno acabou (trigger p/ Gemini).
              - 'state'     : str   → Estado interno atual.
              - 'probability': float → Probabilidade de fala calculada pelo VAD.
        """
        prob = self._vad.predict(pcm_int16)
        is_speech = prob >= SPEECH_THRESHOLD
        now = time.monotonic()

        end_turn = False
        send = False

        if self._state == "SILENCE":
            if is_speech:
                self._state = "SPEAKING"
                send = True

        elif self._state == "SPEAKING":
            if is_speech:
                send = True
            else:
                # Início do hang time
                self._state = "HANG"
                self._hang_start = now
                send = True  # Ainda envia durante hang time

        elif self._state == "HANG":
            if is_speech:
                # Retomou a fala dentro do hang time
                self._state = "SPEAKING"
                send = True
            elif (now - self._hang_start) >= self._hangtime_s:
                # Silêncio por tempo suficiente → emite fim de turno
                self._state = "SILENCE"
                end_turn = True
                send = False
            else:
                # Ainda dentro do hang time → continua enviando silence
                send = True

        return {
            "send": send,
            "end_turn": end_turn,
            "state": self._state,
            "probability": prob,
        }

    def reset(self) -> None:
        """Reseta o controlador para um novo turno."""
        self._vad._reset_state()
        self._state = "SILENCE"
        self._hang_start = 0.0
