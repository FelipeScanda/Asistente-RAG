"""Condiciones de la base parecidas a un texto, por similitud de vectores.

Problema que resuelve: los usuarios nombran enfermedades en español y con
palabras comunes ("hígado graso", "intolerancia a la lactosa"), pero las
condiciones de la base vienen de ClinVar, en inglés y con su nombre técnico
("Hepatic steatosis", "Lactase persistence"). La búsqueda por texto
(``search_variant.similar_conditions``) no las relaciona y el asistente
respondía que no había datos.

Cómo funciona: lee de la base (solo lectura) los nombres de condición de las
variantes publicadas, calcula sus vectores con el mismo modelo de embeddings
que ``concept_search`` (en memoria, con caché en disco; sin pgvector y sin
escribir en ninguna base) y devuelve las más parecidas al texto, sobre un
umbral. Solo **sugiere**: el modelo decide si alguna corresponde a lo que
pidió el usuario y vuelve a buscar con ese nombre exacto, igual que con las
sugerencias por texto.
"""

import hashlib
import logging
import re
from pathlib import Path

import numpy as np

from concept_search import EMBEDDING_PREFIXES, EMBEDDING_BATCH, _normalize, default_embedder
from config import CONCEPT_VECTORS_DIR, EMBEDDING_MODEL


logger = logging.getLogger(__name__)

MAX_SUGGESTIONS = 3
# Similitud mínima para sugerir una condición, por modelo. Más baja que la del
# glosario de conceptos (0,49) porque aquí solo se sugiere: el modelo ve el
# nombre real y decide. Elegida con frases propias, no de los conjuntos de
# evaluación (ver tests/test_condition_search.py y README).
THRESHOLDS = {"embeddinggemma": 0.40}
DEFAULT_THRESHOLD = 0.5


def published_conditions():
    """Nombres de condición distintos de las variantes publicadas (solo lectura)."""

    from search_variant import connect, published_variant_condition

    visible = published_variant_condition("va.variant_id")
    sql = f"""
        SELECT DISTINCT condition_name
        FROM variant_annotation va
        CROSS JOIN LATERAL jsonb_array_elements_text(
            CASE WHEN jsonb_typeof(va.payload->'conditions') = 'array'
                 THEN va.payload->'conditions' ELSE '[]'::jsonb END
        ) AS condition_name
        WHERE {visible}
    """
    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            return sorted({row["condition_name"] for row in cur.fetchall() if row["condition_name"]})


class ConditionIndex:
    """Vectores de una lista de nombres de condición."""

    def __init__(self, names, embedder, model_name, vectors_dir=None):
        self.names = list(names)
        self.embedder = embedder
        self.model_name = model_name
        self.vectors_dir = Path(vectors_dir) if vectors_dir else None
        self._matrix = None

    def _prefixes(self):
        return EMBEDDING_PREFIXES.get(self.model_name.split(":")[0], ("", ""))

    def _cache_path(self):
        if not self.vectors_dir:
            return None
        digest = hashlib.sha256(
            ("\n".join(self.names) + f"|{self.model_name}|{self._prefixes()}").encode("utf-8")
        ).hexdigest()[:16]
        model = re.sub(r"[^A-Za-z0-9.-]+", "_", self.model_name) or "modelo"
        return self.vectors_dir / f"condiciones-{model}-{digest}.npz"

    def build_vectors(self):
        if self._matrix is not None:
            return
        path = self._cache_path()
        if path and path.exists():
            self._matrix = np.load(path)["matrix"]
            return
        texts = [self._prefixes()[1] + name for name in self.names]
        vectors = []
        for start in range(0, len(texts), EMBEDDING_BATCH):
            vectors.extend(self.embedder.embed_documents(texts[start:start + EMBEDDING_BATCH]))
        matrix = _normalize(np.asarray(vectors, dtype=np.float32))
        if matrix.shape[0] != len(texts):
            raise RuntimeError("El modelo de embeddings devolvió una cantidad de vectores inesperada.")
        self._matrix = matrix
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            np.savez(path, matrix=matrix)

    def ranking(self, text, limit=MAX_SUGGESTIONS):
        """[(nombre, similitud), ...] de mayor a menor."""

        if not self.names:
            return []
        self.build_vectors()
        query = _normalize(np.asarray(
            [self.embedder.embed_query(self._prefixes()[0] + text)], dtype=np.float32
        ))[0]
        similarities = self._matrix @ query
        order = np.argsort(-similarities)[:limit]
        return [(self.names[i], float(similarities[i])) for i in order]

    def suggest(self, text, limit=MAX_SUGGESTIONS, threshold=None):
        if threshold is None:
            threshold = THRESHOLDS.get(self.model_name.split(":")[0], DEFAULT_THRESHOLD)
        return [name for name, score in self.ranking(text, limit) if score >= threshold]


_INDEXES = {}


def similar_conditions_by_vector(text, limit=MAX_SUGGESTIONS):
    """Condiciones publicadas parecidas a ``text``; [] si Ollama falla.

    El índice se rehace si cambian las condiciones publicadas (por ejemplo,
    un release nuevo); los vectores quedan en caché en disco.
    """

    if not text or not str(text).strip():
        return []
    try:
        names = published_conditions()
        key = (EMBEDDING_MODEL, tuple(names))
        index = _INDEXES.get(key)
        if index is None:
            _INDEXES.clear()
            index = _INDEXES[key] = ConditionIndex(
                names, default_embedder(), EMBEDDING_MODEL, CONCEPT_VECTORS_DIR,
            )
        return index.suggest(str(text), limit)
    except Exception as error:  # Ollama caído o sin el modelo: solo se pierde la sugerencia.
        logger.warning("Búsqueda vectorial de condiciones no disponible: %s", error)
        return []
