import os, sherpa_onnx

BASE = os.path.expanduser("~/tts-test")
MDIR = os.path.join(BASE, "matcha-icefall-zh-en")

def make_tts(num_threads=4):
    rule_fsts = ",".join(
        os.path.join(MDIR, f) for f in ("date-zh.fst", "number-zh.fst", "phone-zh.fst")
    )
    cfg = sherpa_onnx.OfflineTtsConfig(
        model=sherpa_onnx.OfflineTtsModelConfig(
            matcha=sherpa_onnx.OfflineTtsMatchaModelConfig(
                acoustic_model=os.path.join(MDIR, "model-steps-3.onnx"),
                vocoder=os.path.join(BASE, "vocos-16khz-univ.onnx"),
                lexicon=os.path.join(MDIR, "lexicon.txt"),
                tokens=os.path.join(MDIR, "tokens.txt"),
                data_dir=os.path.join(MDIR, "espeak-ng-data"),
            ),
            provider="cpu",
            debug=False,
            num_threads=num_threads,
        ),
        rule_fsts=rule_fsts,
        max_num_sentences=1,
    )
    return sherpa_onnx.OfflineTts(cfg)
