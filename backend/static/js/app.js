import { getProviders } from "./api.js";
import { initChat } from "./chat.js";
import { initMap } from "./map.js";
import { initSettings } from "./settings.js";

try {
  const providers = await getProviders();
  const settings = initSettings(providers);
  const map = initMap(document.getElementById("map"), document.getElementById("legend"));
  initChat({ settings, map });
} catch (err) {
  const transcript = document.getElementById("transcript");
  if (transcript) transcript.textContent = err.message || "Could not start.";
}
