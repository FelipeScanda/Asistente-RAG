// Ejemplo de integración con la API de Genomin desde JavaScript (Node 18+).
//
// Pensado para el backend de GenomIA: la clave de la API no debe llegar al
// navegador. El mismo código de lectura del streaming sirve en el navegador
// si el backend reenvía los eventos.
//
// Uso:
//   GENOMIA_API_KEY=... node docs/examples/genomin_client.mjs "¿Qué es rs671?"
//
// Variables: GENOMIA_API_URL (por omisión http://127.0.0.1:8000), GENOMIA_API_KEY.

const API_URL = (process.env.GENOMIA_API_URL ?? "http://127.0.0.1:8000").replace(/\/$/, "");
const API_KEY = process.env.GENOMIA_API_KEY;
const headers = { Authorization: `Bearer ${API_KEY}`, "Content-Type": "application/json" };

async function createSession() {
  const response = await fetch(`${API_URL}/v1/sessions`, { method: "POST", headers });
  if (!response.ok) throw new Error(`HTTP ${response.status}: ${await response.text()}`);
  return (await response.json()).session_id;
}

// Lee un cuerpo SSE y entrega {event, data} por cada evento.
// Un evento termina con una línea vacía; las líneas ":" son comentarios.
async function* readEvents(body) {
  const decoder = new TextDecoder();
  let buffer = "";
  for await (const chunk of body) {
    buffer += decoder.decode(chunk, { stream: true });
    let end;
    while ((end = buffer.indexOf("\n\n")) !== -1) {
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      let event = null;
      const data = [];
      for (const line of block.split("\n")) {
        if (line.startsWith(":")) continue;
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).trim());
      }
      if (event) yield { event, data: JSON.parse(data.join("\n") || "{}") };
    }
  }
}

// Pregunta por streaming. `onText(texto)` recibe el texto que se debe mostrar
// en cada momento (provisional y, al final, el oficial). Devuelve el evento done.
async function ask(sessionId, message, { onStatus, onText }) {
  const response = await fetch(`${API_URL}/v1/sessions/${sessionId}/messages/stream`, {
    method: "POST",
    headers,
    body: JSON.stringify({ message }),
  });
  if (!response.ok) {
    // 404: la conversación caducó (crear otra). 409: espera la respuesta
    // anterior. 503: Genomin ocupado o caído (reintentar más tarde).
    throw new Error(`HTTP ${response.status}: ${await response.text()}`);
  }

  let shown = "";
  for await (const { event, data } of readEvents(response.body)) {
    if (event === "status") onStatus(data.message);
    else if (event === "delta") onText((shown += data.text));
    else if (event === "reset") onText((shown = ""));
    else if (event === "done") {
      onText(data.answer); // la respuesta oficial reemplaza a la provisional
      return data;
    } else if (event === "error") throw new Error(data.message);
  }
  throw new Error("La conexión terminó sin respuesta.");
}

async function main() {
  if (!API_KEY) throw new Error("Define GENOMIA_API_KEY.");
  const question = process.argv[2] ?? "¿Qué información tiene GenomIA sobre rs1421085?";
  const sessionId = await createSession();

  // En la terminal solo se puede agregar texto: se imprime lo nuevo de cada
  // actualización y, si el texto cambió por completo, la versión nueva.
  let printed = "";
  const done = await ask(sessionId, question, {
    onStatus: (message) => process.stdout.write(`[${message}]\n`),
    onText: (text) => {
      if (text.startsWith(printed)) process.stdout.write(text.slice(printed.length));
      else process.stdout.write(`\n[Respuesta definitiva]\n${text}`);
      printed = text;
    },
  });

  process.stdout.write("\n");
  for (const notice of done.notices) process.stdout.write(`Aviso: ${notice}\n`);
  process.stdout.write(`(citas: ${done.citations.map((c) => c.id).join(", ") || "ninguna"}; `
    + `total ${(done.latency_ms / 1000).toFixed(1)} s)\n`);
}

main().catch((error) => {
  console.error(`Error: ${error.message}`);
  process.exit(1);
});
