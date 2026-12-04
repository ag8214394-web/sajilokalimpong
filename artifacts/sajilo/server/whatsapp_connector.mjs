import { readFileSync } from "node:fs";
import { ReplitConnectors } from "@replit/connectors-sdk";

try {
  const request = JSON.parse(readFileSync(0, "utf8"));
  const response = await new ReplitConnectors().proxy(
    "whatsapp-business",
    request.path,
    {
      method: request.method || "GET",
      headers: request.headers || {},
      ...(request.body === undefined ? {} : { body: request.body }),
    },
  );
  process.stdout.write(JSON.stringify({
    status: response.status,
    body: await response.text(),
  }));
} catch {
  // Never print request data, identity headers, or connector credentials.
  process.stderr.write("WhatsApp connector request failed.\n");
  process.exitCode = 1;
}
