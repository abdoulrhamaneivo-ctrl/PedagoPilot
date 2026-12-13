"use client";

import { PageHeader } from "@/components/layout/page-header";
import { Avatar } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Select } from "@/components/ui/select";
import { useSession } from "@/components/pedago/session-context";
import { apiRequest, apiStream, createUuid, messageForError } from "@/lib/api-client";
import { cn } from "@/lib/utils";
import {
  BookOpen,
  Bot,
  CalendarDays,
  CheckCheck,
  MessageSquare,
  PanelRight,
  RotateCw,
  Send,
  Sparkles,
  X,
} from "lucide-react";
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";

type ChatMessage = {
  id: string;
  role: "user" | "assistant";
  text: string;
  time: string;
  sources?: string[];
  failed?: boolean;
  loading?: boolean;
};
type Conversation = { id: string; canal: string; cree_le: string; classId: string };
type ConversationSummary = {
  id: string;
  canal: string;
  cree_le: string;
  modifie_le: string;
  classe_ids: string[];
  titre: string;
};
type ConversationHistory = Omit<ConversationSummary, "titre"> & {
  messages: { id: string; role: "user" | "assistant"; contenu: string; cree_le: string; sources: string[] }[];
};
type ReplyEvent = { texte: string; sources: string[]; etat: string };
type RetryTurn = { text: string; key: string };

const suggestions = [
  { text: "Quels modules restent à terminer ?", icon: BookOpen },
  { text: "Quelles séances sont prévues cette semaine ?", icon: CalendarDays },
];

function currentTime() {
  return new Intl.DateTimeFormat("fr-FR", {
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "Africa/Abidjan",
  }).format(new Date());
}

function historyTime(value: string) {
  return new Intl.DateTimeFormat("fr-FR", {
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "Africa/Abidjan",
  }).format(new Date(value));
}

function conversationStorageKey(userId: string, classId: string) {
  return `pedago.assistant.active.${userId}.${classId}`;
}

function sourceLabel(source: string) {
  const labels: Record<string, string> = {
    get_overview: "Tableau de bord",
    list_modules: "Modules",
    get_module: "Détail d’un module",
    list_sessions: "Séances",
    get_schedule: "Planning officiel",
    compare_periods: "Comparaison de périodes",
    list_attention_modules: "Modules à surveiller",
    generate_report: "Rapport",
    list_unreported: "Séances non renseignées",
  };
  return labels[source] ?? source.replaceAll("_", " ");
}

export default function ChatPage() {
  const { user, classes, selectedClass, selectedClassId, setSelectedClassId } = useSession();
  const [conversation, setConversation] = useState<Conversation | null>(null);
  const [threads, setThreads] = useState<ConversationSummary[]>([]);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [openingHistory, setOpeningHistory] = useState(false);
  const [loadedClassId, setLoadedClassId] = useState("");
  const [loadedOwnerId, setLoadedOwnerId] = useState("");
  const [threadsClassId, setThreadsClassId] = useState("");
  const [threadsOwnerId, setThreadsOwnerId] = useState("");
  const [error, setError] = useState("");
  const [retryTurn, setRetryTurn] = useState<RetryTurn | null>(null);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const activeUserId = user?.id ?? "";
  const selectedClassRef = useRef(selectedClassId);
  const activeUserRef = useRef(activeUserId);
  const canChat = user?.role === "DIRECTEUR" || user?.role === "DELEGUE";
  const classContextLoading = Boolean(
    canChat && selectedClassId && (loadedClassId !== selectedClassId || loadedOwnerId !== activeUserId),
  );
  const historyLoading = openingHistory || classContextLoading;
  const visibleThreads = canChat && threadsClassId === selectedClassId && threadsOwnerId === activeUserId ? threads : [];
  const visibleMessages = canChat && loadedClassId === selectedClassId && loadedOwnerId === activeUserId ? messages : [];
  const visibleConversation = canChat && loadedClassId === selectedClassId && loadedOwnerId === activeUserId && conversation?.classId === selectedClassId
    ? conversation
    : null;
  const visibleError = canChat && loadedClassId === selectedClassId && loadedOwnerId === activeUserId ? error : "";

  useEffect(() => {
    selectedClassRef.current = selectedClassId;
  }, [selectedClassId]);

  useEffect(() => {
    activeUserRef.current = activeUserId;
  }, [activeUserId]);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: "smooth" });
  }, [messages]);

  useEffect(() => {
    if (!activeUserId || !selectedClassId || !canChat) return;
    let cancelled = false;

    async function restoreForClass() {
      try {
        const query = new URLSearchParams({ classe_id: selectedClassId });
        const recent = await apiRequest<ConversationSummary[]>(`assistant/conversations/?${query}`);
        if (cancelled) return;
        setThreads(recent);
        setThreadsClassId(selectedClassId);
        setThreadsOwnerId(activeUserId);

        const storageKey = conversationStorageKey(activeUserId, selectedClassId);
        const savedId = window.localStorage.getItem(storageKey);
        if (savedId === "new") {
          setConversation(null);
          setMessages([]);
          setError("");
          setRetryTurn(null);
          return;
        }
        const selected = recent.find((item) => item.id === savedId) ?? recent[0];
        if (!selected) {
          setConversation(null);
          setMessages([]);
          setError("");
          setRetryTurn(null);
          return;
        }

        const history = await apiRequest<ConversationHistory>(`assistant/conversations/${selected.id}/`);
        if (cancelled) return;
        if (!history.classe_ids.includes(selectedClassId)) {
          window.localStorage.removeItem(storageKey);
          setConversation(null);
          setMessages([]);
          setError("");
          setRetryTurn(null);
          return;
        }
        setConversation({ id: history.id, canal: history.canal, cree_le: history.cree_le, classId: selectedClassId });
        setMessages(history.messages.map((item) => ({
          id: item.id,
          role: item.role,
          text: item.contenu,
          time: historyTime(item.cree_le),
          sources: item.sources.map(sourceLabel),
        })));
        setError("");
        setRetryTurn(null);
        window.localStorage.setItem(storageKey, history.id);
      } catch (cause) {
        if (!cancelled) {
          setConversation(null);
          setMessages([]);
          setError(messageForError(cause));
        }
      } finally {
        if (!cancelled) {
          setLoadedClassId(selectedClassId);
          setLoadedOwnerId(activeUserId);
        }
      }
    }

    void restoreForClass();
    return () => { cancelled = true; };
  }, [activeUserId, canChat, selectedClassId]);

  async function refreshThreads(classId = selectedClassId) {
    if (!classId) return;
    try {
      const query = new URLSearchParams({ classe_id: classId });
      const recent = await apiRequest<ConversationSummary[]>(`assistant/conversations/?${query}`);
      if (classId === selectedClassRef.current && activeUserId === activeUserRef.current) {
        setThreads(recent);
        setThreadsClassId(classId);
        setThreadsOwnerId(activeUserId);
      }
    } catch {
      // A failed refresh must not hide a response already received from the assistant.
    }
  }

  async function openConversation(thread: ConversationSummary) {
    if (busy || historyLoading || !activeUserId || !selectedClassId) return;
    setOpeningHistory(true);
    setError("");
    try {
      const history = await apiRequest<ConversationHistory>(`assistant/conversations/${thread.id}/`);
      if (selectedClassRef.current !== selectedClassId || activeUserRef.current !== activeUserId) return;
      if (!history.classe_ids.includes(selectedClassId)) throw new Error("Cette discussion ne concerne pas la classe sélectionnée.");
      setConversation({ id: history.id, canal: history.canal, cree_le: history.cree_le, classId: selectedClassId });
      setMessages(history.messages.map((item) => ({
        id: item.id,
        role: item.role,
        text: item.contenu,
        time: historyTime(item.cree_le),
        sources: item.sources.map(sourceLabel),
      })));
      window.localStorage.setItem(conversationStorageKey(activeUserId, selectedClassId), history.id);
    } catch (cause) {
      setError(messageForError(cause));
    } finally {
      setOpeningHistory(false);
    }
  }

  async function send(text: string, retry?: RetryTurn) {
    const clean = text.trim();
    if (!clean || busy || historyLoading || !selectedClassId || user?.role === "ADMIN_PLATEFORME") return;
    const requestedClassId = selectedClassId;
    const requestedUserId = activeUserId;
    const key = retry?.key ?? createUuid();
    const replyId = "reply-" + key;
    setBusy(true);
    setError("");
    setRetryTurn(null);
    setDraft("");
    if (!retry) {
      setMessages((items) => [
        ...items,
        { id: createUuid(), role: "user", text: clean, time: currentTime() },
        { id: replyId, role: "assistant", text: "", time: currentTime(), loading: true },
      ]);
    } else {
      setMessages((items) =>
        items.map((item) => item.id === replyId ? { ...item, loading: true, failed: false } : item),
      );
    }

    try {
      let activeConversation = conversation;
      if (!activeConversation || activeConversation.classId !== selectedClassId) {
        const created = await apiRequest<Omit<Conversation, "classId">>("assistant/conversations/", {
          method: "POST",
          body: JSON.stringify({ classe_id: selectedClassId }),
        });
        activeConversation = { ...created, classId: selectedClassId };
        if (selectedClassRef.current === requestedClassId && activeUserRef.current === requestedUserId) {
          setConversation(activeConversation);
          window.localStorage.setItem(conversationStorageKey(activeUserId, requestedClassId), activeConversation.id);
        }
      }

      const response = await apiStream(
        "assistant/conversations/" + activeConversation.id + "/messages/",
        {
          method: "POST",
          headers: { "Idempotency-Key": key },
          body: JSON.stringify({ message: clean }),
        },
      );
      if (!response.body) throw new Error("Le flux de réponse est vide.");

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let answered = false;
      while (true) {
        const chunk = await reader.read();
        buffer += decoder.decode(chunk.value, { stream: !chunk.done });
        const frames = buffer.split(/\r?\n\r?\n/);
        buffer = chunk.done ? "" : frames.pop() ?? "";
        if (chunk.done && frames.length === 0 && buffer.trim()) frames.push(buffer);
        for (const frame of frames) {
          const lines = frame.split(/\r?\n/);
          const eventName = lines.find((line) => line.startsWith("event: "))?.slice(7);
          const dataLine = lines
            .filter((line) => line.startsWith("data: "))
            .map((line) => line.slice(6))
            .join("\n");
          if (eventName === "reponse" && dataLine) {
            const answer = JSON.parse(dataLine) as ReplyEvent;
            answered = true;
            if (selectedClassRef.current === requestedClassId && activeUserRef.current === requestedUserId) {
              setMessages((items) =>
                items.map((item) =>
                  item.id === replyId
                    ? { ...item, text: answer.texte, sources: answer.sources.map(sourceLabel), time: currentTime(), loading: false }
                    : item,
                ),
              );
            }
          }
        }
        if (chunk.done) break;
      }
      if (!answered) {
        throw new Error("La réponse du serveur est incomplète. Réessayez sans renvoyer la question.");
      }
      void refreshThreads(requestedClassId);
    } catch (cause) {
      const message = messageForError(cause);
      if (selectedClassRef.current === requestedClassId && activeUserRef.current === requestedUserId) {
        setError(message);
        setRetryTurn({ text: clean, key });
        setMessages((items) =>
          items.map((item) =>
            item.id === replyId ? { ...item, loading: false, failed: true, time: currentTime() } : item,
          ),
        );
      }
    } finally {
      setBusy(false);
      inputRef.current?.focus();
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void send(draft);
  }

  function onInputKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      if (draft.trim()) void send(draft);
    }
  }

  function newConversation() {
    if (activeUserId && selectedClassId) {
      window.localStorage.setItem(conversationStorageKey(activeUserId, selectedClassId), "new");
    }
    setConversation(null);
    setMessages([]);
    setError("");
    setRetryTurn(null);
    inputRef.current?.focus();
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Assistant pédagogique"
        description="Posez vos questions sur les modules, le planning et le suivi de votre classe."
        actions={
          selectedClass && (
            <Badge variant="info" className="max-w-[240px] truncate">
              {selectedClass.nom}
            </Badge>
          )
        }
      />

      <Card className="flex min-h-[min(72vh,48rem)] overflow-hidden">
        <aside className="hidden w-64 shrink-0 flex-col border-r border-border bg-muted/20 md:flex">
          <div className="flex items-center justify-between border-b border-border px-4 py-3.5">
            <h2 className="text-sm font-semibold">Discussions</h2>
            <Button size="icon-sm" variant="ghost" aria-label="Nouvelle discussion" onClick={newConversation}>
              <RotateCw className="h-4 w-4" />
            </Button>
          </div>
          {classes.length > 0 && (
            <div className="border-b border-border p-3">
              <Select
                label="Classe active"
                value={selectedClassId}
                onChange={(event) => setSelectedClassId(event.target.value)}
                disabled={busy}
              >
                {classes.map((item) => (
                  <option key={item.id} value={item.id}>{item.nom} · {item.promotion}</option>
                ))}
              </Select>
            </div>
          )}
          <div className="min-h-0 flex-1 overflow-y-auto p-2">
            {historyLoading && <p className="px-2 py-3 text-xs text-muted-foreground">Chargement des discussions…</p>}
            {!historyLoading && visibleThreads.length === 0 && (
              <p className="px-2 py-3 text-xs leading-relaxed text-muted-foreground">Aucune discussion pour cette classe. Posez une question pour commencer.</p>
            )}
            <nav aria-label="Discussions précédentes" className="space-y-1">
              {visibleThreads.map((thread) => (
                <button
                  key={thread.id}
                  type="button"
                  onClick={() => void openConversation(thread)}
                  disabled={busy || historyLoading}
                  aria-current={conversation?.id === thread.id ? "page" : undefined}
                  className={cn(
                    "w-full rounded-lg px-3 py-2.5 text-left transition-colors hover:bg-muted disabled:opacity-60",
                    conversation?.id === thread.id && "bg-primary/8 text-primary ring-1 ring-primary/15",
                  )}
                >
                  <span className="block truncate text-xs font-medium">{thread.titre}</span>
                  <span className="mt-1 block text-2xs text-muted-foreground">
                    {new Intl.DateTimeFormat("fr-FR", { dateStyle: "short", timeStyle: "short", timeZone: "Africa/Abidjan" }).format(new Date(thread.modifie_le))}
                  </span>
                </button>
              ))}
            </nav>
          </div>
          <div className="mt-auto border-t border-border p-4 text-xs leading-relaxed text-muted-foreground">
            Les réponses s’appuient sur les données serveur accessibles à votre rôle.
          </div>
        </aside>

        <section className="flex min-w-0 flex-1 flex-col">
          <header className="flex items-center gap-3 border-b border-border px-4 py-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-primary/10 text-primary">
              <Bot className="h-5 w-5" />
            </div>
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-semibold">Assistant pédagogique</p>
              <p className="truncate text-xs text-muted-foreground">
                {selectedClass ? selectedClass.nom + " · " + selectedClass.promotion : "Aucune classe active"}
              </p>
            </div>
            {classes.length > 0 && (
              <div className="w-52 md:hidden">
                <Select
                  label="Classe"
                  value={selectedClassId}
                  onChange={(event) => setSelectedClassId(event.target.value)}
                  disabled={busy}
                  aria-label="Classe active"
                >
                  {classes.map((item) => (
                    <option key={item.id} value={item.id}>{item.nom}</option>
                  ))}
                </Select>
              </div>
            )}
            <Button
              size="sm"
              variant="ghost"
              onClick={newConversation}
              disabled={busy || historyLoading}
              className="inline-flex shrink-0"
            >
              <RotateCw className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Nouvelle discussion</span>
            </Button>
            <Button
              size="icon"
              variant="ghost"
              aria-label={detailsOpen ? "Fermer les détails" : "Afficher les détails"}
              onClick={() => setDetailsOpen((value) => !value)}
              className="hidden lg:inline-flex"
            >
              {detailsOpen ? <X className="h-4 w-4" /> : <PanelRight className="h-4 w-4" />}
            </Button>
          </header>

          {visibleThreads.length > 0 && (
            <div className="border-b border-border px-3 py-2 md:hidden">
              <Select
                aria-label="Discussion précédente"
                value={visibleConversation?.id ?? "new"}
                onChange={(event) => {
                  if (event.target.value === "new") {
                    newConversation();
                  } else {
                    const thread = visibleThreads.find((item) => item.id === event.target.value);
                    if (thread) void openConversation(thread);
                  }
                }}
                disabled={busy || historyLoading}
              >
                <option value="new">Nouvelle discussion</option>
                {visibleThreads.map((thread) => <option key={thread.id} value={thread.id}>{thread.titre}</option>)}
              </Select>
            </div>
          )}

          <div
            ref={scrollRef}
            className="flex-1 space-y-4 overflow-y-auto bg-gradient-to-b from-muted/30 to-transparent px-4 py-5 sm:px-6"
            aria-live="polite"
            aria-relevant="additions text"
          >
            {visibleMessages.length === 0 && (
              <div className="mx-auto flex min-h-72 max-w-xl flex-col items-center justify-center py-10 text-center">
                <span className="flex h-12 w-12 items-center justify-center rounded-2xl bg-primary/10 text-primary">
                  <Sparkles className="h-5 w-5" />
                </span>
                <h2 className="mt-4 text-base font-semibold">{historyLoading ? "Chargement de la discussion…" : "Que souhaitez-vous savoir ?"}</h2>
                <p className="mt-1 max-w-sm text-sm leading-relaxed text-muted-foreground">
                  Interrogez naturellement le programme de la classe. L’assistant consulte les outils pédagogiques autorisés.
                </p>
                <div className="mt-5 grid w-full gap-2 sm:grid-cols-2">
                  {suggestions.map(({ text, icon: Icon }) => (
                    <button
                      key={text}
                      type="button"
                      onClick={() => void send(text)}
                      disabled={!selectedClassId || !canChat || busy || historyLoading}
                      className="flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-3 text-left text-xs font-medium transition-colors duration-150 hover:border-primary/30 hover:bg-primary/5 disabled:opacity-50"
                    >
                      <Icon className="h-4 w-4 shrink-0 text-primary" />
                      {text}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {visibleMessages.map((message) => (
              <div key={message.id} className={cn("flex gap-2.5", message.role === "user" && "flex-row-reverse")}>
                {message.role === "assistant" && (
                  <Avatar name="Assistant pédagogique" size="sm" className="mt-1 bg-primary/10 text-primary" />
                )}
                <article
                  className={cn(
                    "max-w-[88%] rounded-2xl px-3.5 py-3 text-sm leading-relaxed shadow-card sm:max-w-[75%]",
                    message.role === "user"
                      ? "rounded-br-md bg-primary text-primary-foreground"
                      : "rounded-bl-md border border-border bg-card",
                  )}
                >
                  <p className={cn("mb-1 text-2xs font-semibold", message.role === "user" ? "text-primary-foreground/75" : "text-primary")}>
                    {message.role === "user" ? "Vous" : "Assistant PÉDAGO PILOT"}
                  </p>
                  {message.loading ? (
                    <div className="flex items-center gap-2 py-1 text-muted-foreground">
                      <span className="flex gap-1" aria-hidden="true">
                        <i className="h-1.5 w-1.5 animate-pulse rounded-full bg-primary" />
                        <i className="h-1.5 w-1.5 animate-pulse rounded-full bg-primary [animation-delay:120ms]" />
                        <i className="h-1.5 w-1.5 animate-pulse rounded-full bg-primary [animation-delay:240ms]" />
                      </span>
                      Consultation des données…
                    </div>
                  ) : message.failed ? (
                    <p className="text-destructive">La réponse n’a pas abouti. Votre question est conservée pour réessayer.</p>
                  ) : (
                    <p className="whitespace-pre-wrap">{message.text}</p>
                  )}
                  {!message.loading && !message.failed && (
                    <div className={cn("mt-1 flex items-center justify-end gap-1 text-2xs", message.role === "user" ? "text-primary-foreground/70" : "text-muted-foreground")}>
                      {message.time}
                      {message.role === "user" && <CheckCheck className="h-3 w-3" />}
                    </div>
                  )}
                  {!!message.sources?.length && (
                    <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-border/70 pt-2.5">
                      <span className="text-2xs text-muted-foreground">Données consultées :</span>
                      {message.sources.map((source) => <Badge key={source} variant="secondary" className="text-2xs">{source}</Badge>)}
                    </div>
                  )}
                  {message.failed && retryTurn && message.id === "reply-" + retryTurn.key && (
                    <Button size="sm" variant="outline" className="mt-2" onClick={() => void send(retryTurn.text, retryTurn)} disabled={busy}>
                      <RotateCw className="h-3.5 w-3.5" />Réessayer
                    </Button>
                  )}
                </article>
              </div>
            ))}

            {visibleError && (
              <div role="alert" className="rounded-lg border border-destructive/25 bg-destructive/5 px-3 py-2 text-xs text-destructive">
                {visibleError}
              </div>
            )}
            {!selectedClassId && (
              <p className="text-center text-xs text-warning">Aucune classe n’est attribuée à votre compte.</p>
            )}
            {user?.role === "ADMIN_PLATEFORME" && (
              <p className="text-center text-xs text-warning">L’assistant pédagogique est réservé aux Directeurs et Délégués.</p>
            )}
          </div>

          <form onSubmit={submit} className="flex items-end gap-2 border-t border-border bg-card p-3 sm:px-4">
            <textarea
              ref={inputRef}
              aria-label="Votre question à l’assistant"
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={onInputKeyDown}
              rows={1}
              maxLength={3000}
              placeholder="Écrivez votre question…"
              className="max-h-36 min-h-11 flex-1 resize-y rounded-lg border border-input bg-background px-3 py-3 text-sm outline-none transition-colors placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/25"
              disabled={busy || historyLoading || !selectedClassId || !canChat}
            />
            <Button type="submit" aria-label="Envoyer la question" className="h-11 w-11 shrink-0 px-0" disabled={busy || historyLoading || !draft.trim() || !selectedClassId || !canChat} isLoading={busy || historyLoading}>
              {!busy && <Send className="h-4 w-4" />}
            </Button>
          </form>
          <p className="px-4 pb-3 text-2xs text-muted-foreground">
            Entrée pour envoyer · Maj + Entrée pour un retour à la ligne
          </p>
        </section>

        {detailsOpen && (
          <aside className="hidden w-64 shrink-0 flex-col border-l border-border bg-card lg:flex">
            <div className="flex items-center justify-between border-b border-border px-4 py-3">
              <h2 className="text-sm font-semibold">Périmètre</h2>
              <Button size="icon-sm" variant="ghost" onClick={() => setDetailsOpen(false)} aria-label="Fermer les détails">
                <X className="h-4 w-4" />
              </Button>
            </div>
            <div className="space-y-4 p-4">
              <div>
                <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Classe interrogée</p>
                <p className="mt-1 text-sm font-medium">{selectedClass?.nom ?? "Aucune classe"}</p>
                {selectedClass && <p className="text-xs text-muted-foreground">{selectedClass.promotion}</p>}
              </div>
              <div className="rounded-lg bg-muted/50 p-3">
                <div className="flex items-center gap-2 text-sm font-medium">
                  <MessageSquare className="h-4 w-4 text-primary" /> Conversation
                </div>
                <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
                  {visibleConversation ? "Échange lié à la classe actuellement sélectionnée." : "La conversation sera créée à l’envoi du premier message."}
                </p>
              </div>
              <div>
                <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Sources possibles</p>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  <Badge variant="secondary"><BookOpen className="mr-1 h-3 w-3" />Modules</Badge>
                  <Badge variant="secondary"><CalendarDays className="mr-1 h-3 w-3" />Planning</Badge>
                </div>
              </div>
              <div className="rounded-lg border border-border p-3 text-xs leading-relaxed text-muted-foreground">
                L’assistant répond à partir des données disponibles et autorisées. Il ne modifie pas le planning ni les déclarations.
              </div>
            </div>
          </aside>
        )}
      </Card>
    </div>
  );
}
