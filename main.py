import os
from datetime import datetime
import json

# Dipendenze Bot
import telebot
from telebot import types, util

# Dipendenze Firebase
import firebase_admin
from firebase_admin import credentials
from firebase_admin import firestore

# ==============================================================================
# ====== CONFIGURAZIONE BOT & FIREBASE (Modificare i valori qui sotto!) =======
# ==============================================================================

# TOKEN DEL BOT: Legge il valore dalla variabile d'ambiente TELEGRAM_TOKEN
TOKEN = os.environ.get("TELEGRAM_TOKEN")

# ID CHAT & CANALE (i tuoi ID esistenti)
CHAT_ID = -1003314992696      # ID del tuo gruppo
CHANNEL_ID = -1003410448226   # ID del tuo canale
VETRINA_TOPIC_ID = 44         # ID topic "Vetrina" nel gruppo

# VARIABILI FIREBASE
# Non abbiamo bisogno del percorso CRED_PATH, ma carichiamo il contenuto JSON
COLLECTION_NAME = "oca_members"

# ==============================================================================
# ====== INIZIALIZZAZIONE FIREBASE E BOT =======================================
# ==============================================================================

if not TOKEN:
    print("ERRORE: Il token TELEGRAM_TOKEN non è impostato nelle Secrets di Replit.")
    exit(1)

bot = telebot.TeleBot(TOKEN, parse_mode=None)

db = None
collection_ref = None

try:
    # 1. Recupera la stringa JSON dal secret di Replit
    cred_json_string = os.environ.get("FIREBASE_CREDENTIALS")
    if not cred_json_string:
        raise ValueError("FIREBASE_CREDENTIALS non è impostato nelle Secrets di Replit.")

    # 2. Carica il JSON come oggetto Python
    cred_dict = json.loads(cred_json_string)

    # 3. Inizializza Firebase dal dizionario delle credenziali
    cred = credentials.Certificate(cred_dict)
    firebase_admin.initialize_app(cred)

    db = firestore.client()
    collection_ref = db.collection(COLLECTION_NAME)
    print("Connessione a Firebase Firestore riuscita e chiavi segrete caricate.")
except Exception as e:
    print(f"ERRORE GRAVE: Impossibile inizializzare Firebase. Dettaglio: {e}")
    exit(1)

# ==============================================================================
# ====== GESTIONE DEI DATI FIREBASE ============================================
# ==============================================================================

# Dizionario in memoria che funge da cache dei dati
members = {}

def load_all_members():
    """Carica tutti i membri dal database Firestore all'avvio."""
    global members
    members = {}
    try:
        # Scarica tutti i documenti (membri) dalla collezione
        docs = collection_ref.stream()
        for doc in docs:
            data = doc.to_dict()
            # L'ID del documento è lo user_id
            members[doc.id] = data 
        print(f"Caricati {len(members)} membri da Firestore.")
    except Exception as e:
        print(f"Errore nel caricamento iniziale dei membri da Firestore: {e}")
    return members

def save_member_to_db(member_row):
    """Salva un singolo membro (documento) nel database Firestore."""
    uid = member_row.get("user_id")
    if not uid:
        print("Errore: Impossibile salvare membro senza user_id.")
        return
    try:
        # Usa il user_id come ID del documento
        collection_ref.document(uid).set(member_row)
    except Exception as e:
        print(f"Errore nel salvataggio di {uid}: {e}")

def delete_member_from_db(uid: str):
    """Rimuove un membro (documento) dal database Firestore."""
    try:
        collection_ref.document(uid).delete()
    except Exception as e:
        print(f"Errore nella rimozione di {uid}: {e}")

# Carica i dati all'avvio
members = load_all_members()

# ==============================================================================
# ====== LOGICA DI AGGIORNAMENTO DATI ==========================================
# ==============================================================================

def now_str():
    """Restituisce la stringa dell'ora corrente."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def ensure_member(user):
    """Crea o aggiorna la riga base per l'utente, la salva nel DB e aggiorna la cache."""
    uid = str(user.id)
    # Recupera dalla cache o crea un nuovo record di default
    row = members.get(uid, {
        "user_id": uid,
        "username": "",
        "first_name": "",
        "join_chat": "",
        "join_channel": "",       # "si" / "no" / ""
        "last_vetrina_post": "",
        "note": "",
    })

    # Aggiorna username e nome ogni volta che l'utente interagisce
    row["username"] = f"@{user.username}" if user.username else row.get("username", "")
    row["first_name"] = user.first_name or row.get("first_name", "")

    # Aggiorna la cache e salva subito su Firestore
    members[uid] = row 
    save_member_to_db(row)
    return row

def update_channel_flag(row, user_id: int):
    """Aggiorna join_channel a 'si' o 'no' in base all'iscrizione al canale e salva."""
    try:
        cm = bot.get_chat_member(CHANNEL_ID, user_id)
        status = cm.status
        nuovo_stato = "si" if status in ("member", "administrator", "creator") else "no"
    except Exception:
        # Se non riusciamo a leggere, lasciamo il valore esistente o "no"
        nuovo_stato = row.get("join_channel", "") or "no"

    if row.get("join_channel") != nuovo_stato:
        row["join_channel"] = nuovo_stato
        # Non serve chiamare save_member_to_db qui, sarà chiamato da ensure_member 
        # o dal handler che chiama update_channel_flag.

# ====== SYNC INIZIALE CON IL CANALE (Aggiorna flag all'avvio) ======
def initial_channel_sync():
    cambi = 0
    # Usiamo list() per iterare su una copia, in caso di modifiche al dizionario
    for uid, row in list(members.items()):
        try:
            cm = bot.get_chat_member(CHANNEL_ID, int(uid))
            status = cm.status
            nuovo = "si" if status in ("member", "administrator", "creator") else "no"
        except Exception:
            # In caso di errore (es. utente bloccato), usa il vecchio valore o "no"
            nuovo = row.get("join_channel", "") or "no"

        if row.get("join_channel") != nuovo:
            row["join_channel"] = nuovo
            members[uid] = row
            save_member_to_db(row) # Salva la riga modificata su Firestore
            cambi += 1

    print(f"Sync iniziale canale completata, righe aggiornate: {cambi}")

initial_channel_sync()

# ==============================================================================
# ====== HANDLER BOT TELEGRAM (LOGICA) =========================================
# ==============================================================================

# ====== NUOVI MEMBRI NEL GRUPPO ======
@bot.message_handler(content_types=["new_chat_members"])
def handle_new_chat_members(message):
    if message.chat.id != CHAT_ID:
        return
    for u in message.new_chat_members:
        if u.is_bot:
            continue
        row = ensure_member(u)
        if not row.get("join_chat"):
            row["join_chat"] = now_str()
        update_channel_flag(row, u.id)
        # ensure_member e update_channel_flag (indirettamente) chiamano save_member_to_db
        print("Aggiornato join_chat / join_channel per nuovi membri.")

# ====== MEMBRI CHE ESCONO DAL GRUPPO ======
@bot.message_handler(content_types=["left_chat_member"])
def handle_left_chat_member(message):
    if message.chat.id != CHAT_ID:
        return
    u = message.left_chat_member
    if u.is_bot:
        return
    uid = str(u.id)
    if uid in members:
        del members[uid]
        delete_member_from_db(uid) # Elimina da Firestore
        print(f"Rimossa riga per utente uscito: {u.username or u.first_name}")

# ====== MESSAGGI NEL TOPIC VETRINA ======
@bot.message_handler(func=lambda m: m.chat.id == CHAT_ID and m.message_thread_id == VETRINA_TOPIC_ID)
def handle_vetrina_message(message):
    u = message.from_user
    if u.is_bot:
        return
    row = ensure_member(u)
    row["last_vetrina_post"] = now_str()
    update_channel_flag(row, u.id)

    # Dato che ensure_member salva l'intera riga, i campi aggiornati vengono salvati
    # Se la flag del canale è cambiata, è già inclusa nel salvataggio
    save_member_to_db(row) 
    print(f"Aggiornato last_vetrina_post / join_channel per {row['username'] or row['first_name']}")

# ====== QUALSIASI MESSAGGIO NEL GRUPPO (tranne Vetrina) ======
@bot.message_handler(func=lambda m: m.chat.id == CHAT_ID and m.message_thread_id != VETRINA_TOPIC_ID)
def handle_any_message(message):
    """Registra tutti quelli che scrivono in chat (esclusa Vetrina)."""
    u = message.from_user
    if u.is_bot:
        return
    row = ensure_member(u)
    if not row.get("join_chat"):
        row["join_chat"] = now_str()
    update_channel_flag(row, u.id)

    # Salvataggio già gestito da ensure_member()
    save_member_to_db(row) 
    print(f"Aggiornato join_chat/join_channel per {row['username'] or row['first_name']}")

print("Tracker OCA avviato con Firestore. CTRL+C per fermare.")
bot.infinity_polling(allowed_updates=util.update_types)