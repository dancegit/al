// The plugin's texts people read: its ticks' labels.

import { layersPlugin } from "./plugin.ts";

/** The plugin's catalog (English and German). */
export const messages = layersPlugin.messages({
	en: {
		tickRead: "Read",
		tickAct: "Launch",
		tickReview: "Review",
		title: "al dashboard",
		queue: "Needs you",
	},
	de: {
		tickRead: "Lesen",
		tickAct: "Starten",
		tickReview: "Prüfen",
		title: "al Dashboard",
		queue: "Entscheidungen",
	},
});
