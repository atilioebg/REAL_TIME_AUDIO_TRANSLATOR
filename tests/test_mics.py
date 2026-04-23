import sounddevice as sd
import numpy as np

def test_mics():
    print("INICIANDO TESTE DE MICROFONES. POR FAVOR, FALE CONTINUAMENTE ENQUANTO O TESTE RODA...")
    devices = sd.query_devices()
    
    valid_mics = []
    for idx, dev in enumerate(devices):
        if dev['max_input_channels'] > 0:
            name = dev['name']
            # Ignorar cabos virtuais e mapeadores genéricos para focar no hardware
            if 'CABLE' in name or 'Mapeador' in name or 'Driver de captura' in name:
                continue
            valid_mics.append((idx, name))

    for idx, name in valid_mics:
        print(f"\nTestando [{idx}] {name}...")
        try:
            # Tenta gravar 2 segundos a 16kHz
            audio = sd.rec(int(2 * 16000), samplerate=16000, channels=1, dtype='int16', device=idx)
            sd.wait()
            peak = np.max(np.abs(audio))
            rms = np.sqrt(np.mean(audio.astype(np.float32)**2))
            
            status = "SILÊNCIO ABSOLUTO" if peak == 0 else f"ÁUDIO DETECTADO! Pico: {peak}"
            print(f"  -> Resultado: {status}")
            
        except Exception as e:
            print(f"  -> FALHOU ou formato incompatível.")

if __name__ == "__main__":
    test_mics()
