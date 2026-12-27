import { api } from "@/lib/api";

export function interpretVoice(transcript: string) {
  return api.interpretVoice(transcript);
}

export function askLLM(question: string) {
  return api.askAssistant(question);
}
