# Recall: baseline y mejoras (fase 2, separada de Hive)

## Método

`bench/recall_eval.py` corre `isymem recall` en proceso y mide **lo que el agente lee** (las líneas
impresas), no el ranking interno. Banco: `bench/recall_fixture.py`, 34 memorias con la forma del banco
de ISyCo (reglas feedback, hubs con ledger, estado de proyecto, una nota vieja reemplazada, una
contradicción Windows/Linux, un casi duplicado y relleno). Fechas fijas, reproducible.

- `bench/recall_queries.json`: 18 consultas etiquetadas (español e inglés). Sobre ellas se diagnosticó.
- `bench/recall_queries_holdout.json`: 10 consultas escritas después de diseñar los cambios. Se
  evaluaron una vez antes del último ajuste (normalizar la `e` final del stem, motivado por un test
  unitario), así que ya no son un holdout estricto.

Contra tu banco real: `python3 bench/recall_eval.py --bank ~/.claude/projects/-home-danny-Development-ISyCo/memory --queries <tus consultas>.json`.
No lo pude correr: esa carpeta no es accesible desde aquí.

## Resultados

| Métrica | Base (18) | Después (18) | Base holdout (10) | Después holdout (10) |
|---|---|---|---|---|
| hit@1 | 0.72 | 0.83 | 0.50 | 0.90 |
| hit@3 | 0.83 | 1.00 | 0.80 | 0.90 |
| MRR | 0.79 | 0.91 | 0.63 | 0.90 |
| Regla correcta en top 3 ante una acción riesgosa | 0.78 | 1.00 | 0.60 | 0.80 |
| Línea del fallo/regla documentado visible | 0.00 | 1.00 | 0.33 | 1.00 |
| Nota vigente por encima de la obsoleta | 0.50 | 1.00 | 0.00 | 1.00 |
| Obsoleta marcada como tal | 0.00 | 1.00 | 0.00 | 1.00 |
| Casi duplicados mostrados por separado en top 3 | 1.00 | 0.00 | — | — |
| Tokens por recall (≈ bytes/4) | 147 | 154 | 136 | 138 |
| Latencia en proceso | ~2 ms | ~3 ms | ~2 ms | ~5 ms |

JSON completo: `bench/recall-{baseline,after,holdout-baseline,holdout-after}.json`.

## Qué falló en la base y qué cambié

1. **Los fallos y reglas anotados como líneas no aparecían.** Recall solo imprimía el nombre del hub.
   Ahora puntúa cada ancla abierta (`fail todo rule state idea`, no `done/fixed`) y muestra hasta 4
   líneas bajo `líneas (L2, hechos abiertos)`. Es el nivel L2 que ya existía, traído al recall.
2. **Lo vigente perdía contra lo obsoleto.** Nueva convención explícita: el cuerpo de la memoria nueva
   dice `Supersedes [[vieja]]`. La nueva hereda la puntuación de la vieja (contesta lo mismo aunque
   use otras palabras) y la vieja baja a ×0.35 y se marca `[SUPERSEDED by …]`. Sin la convención no
   cambia nada: no hay heurística de fechas que pueda esconder algo por error.
3. **Las reglas quedaban debajo del ruido del proyecto.** `feedback`/`user` ×1.3: recall se usa antes
   de actuar y la regla que gobierna la acción es lo más valioso.
4. **El stem cortaba mal** (`deleting`/`delete`, `creates`/`create`). Ahora quita una flexión común y
   normaliza la `e` final antes de cortar a 6.
5. **Casi duplicados ocupaban dos lugares.** Mismo proyecto y Jaccard ≥ 0.4 entre descripciones →
   una sola línea con `(≈ otro: casi duplicado, consolidar)`.
6. Glosas español→inglés nuevas (idioma, contestar, ventana, archivos, viejos, …).

## Lo que sigue sin resolverse (y por qué no metí embeddings)

Quedan fallos de vocabulario puro: `pkill` no encuentra "kill", y "limpiar carpetas" depende de las
glosas. Un modelo de embeddings podría ayudar ahí, pero agregaría una dependencia y latencia sin
evidencia de que el problema sea frecuente en tu banco real. El siguiente paso es correr el
evaluador contra tu banco con 20–30 consultas reales tuyas y decidir con esos números.

Contradicciones sin `Supersedes` (dos notas actuales que dicen cosas distintas) no se detectan
solas; `isymem doctor` tampoco las ve todavía.

## V1.1 (RECALL-01)

- `Supersedes [[x]]` se resuelve como grafo: cadenas transitivas (la nota vieja apunta a la cabeza
  actual), ciclos sin degradación y con aviso, dos reemplazos de la misma nota marcados como conflicto,
  referencias a notas inexistentes ignoradas y reportadas por `doctor`.
- El plegado de casi-duplicados solo aplica a hechos simples. Reglas (`feedback`/`user`), notas con una
  obligación o con una línea `@rule`, y notas unidas por Supersedes se muestran siempre; si se parecen
  a otra, se marcan "casi duplicado; contiene una regla u obligación, no se pliega".
- Banco sintético: mismas métricas que V1 salvo `dup_in_top3` 0 → 1, a propósito (`bench/recall-v11.json`,
  `bench/recall-holdout-v11.json`).
- Banco real: `bench/recall_real_bank.sh <banco> <consultas.json>` compara V1 (`4ab7273`) con V1.1 en
  solo lectura. No se ejecutó: el banco no es accesible desde aquí.
