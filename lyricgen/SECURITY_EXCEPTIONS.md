# Excepciones temporales de dependencias

El gate `backend/scripts/security_audit.py` permite únicamente los IDs exactos
de `backend/security_exceptions.json`; una excepción nueva o vencida rompe CI.
Una excepción ausente también rompe CI, salvo las marcadas
`platform_variant`: esos IDs siguen permitidos y sujetos a vencimiento cuando
aparecen, pero pip-audit no los reporta de forma uniforme entre la rueda macOS
de Torch y la rueda Linux `+cpu` del índice de PyTorch.

## Excepción activa (29-dic-2026)

- `pillow` `CVE-2026-137940`, vence el 16-ene-2027. Pillow 13.0.0 es la última
  versión publicada en PyPI. El arreglo está anunciado para 13.1.0 el
  2-ene-2027 (confirmado por un mantenedor el 27-dic-2026). El fallo es un
  overflow en `ImageMath` al dividir o hacer módulo con `-1` sobre una imagen
  modo I; este backend no importa `ImageMath`. Cuando salga 13.1.0 hay que
  subir el pin y borrar esta excepción.

`transformers` 5.18.0 → 5.27.1 cierra `CVE-2026-145808` (parcheado desde
5.25.0). El backend usa la librería para CTC y LoRA, con
`trust_remote_code=False`; no corre `transformers serve`.

Torch 2.13.0 (CPU en Linux) sigue sin los avisos del baseline anterior.
TorchAudio 2.11.1 usa la ABI estable y admite Torch >= 2.11. Sus releases
conservan `forced_align`. La lectura acotada de audio se hace con SoundFile,
porque `torchaudio.info` y los backends anteriores de `load` sí se retiraron.
Se mantienen el modelo, su commit inmutable, `trust_remote_code=False`, los
umbrales y el algoritmo CTC.

Fuentes: https://github.com/pytorch/audio/releases/tag/v2.11.1,
https://github.com/pytorch/audio/releases/tag/v2.10.0,
https://pypi.org/pypi/torch/2.13.0/json,
https://nvd.nist.gov/vuln/detail/cve-2026-137940,
https://github.com/python-pillow/Pillow/issues/11107 y
https://github.com/advisories/GHSA-p9cj-vqc4-6qf6.

El gate sigue fallando ante cualquier aviso nuevo no revisado; no se modificó
el auditor ni se desactivó ningún control de CI.
