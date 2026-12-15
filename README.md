# Django Chatbot

Ordering assistant for Ponto Frio Distribuidora, a food and drink business. Customers order by chatting in Portuguese with an AI model that runs on your own computer through [Ollama](https://ollama.com), with no API costs.

## How it works

A small local model is good at understanding sentences and bad at following business rules, so the two jobs are separated:

1. **The model extracts the order** from the conversation as structured JSON.
2. **The code validates it**: only menu items, valid quantities, and only information the customer actually typed.
3. **The code decides the next step**: what is still missing and what to ask.
4. **The customer confirms with a button.** The model never sets prices, totals or confirms an order.

## Features

- Menu managed in the Django admin and read from the database
- Order draft with items, name, phone, delivery or pickup, address and payment method
- Confirmed orders listed in the admin, keeping the price the customer saw
- Saved conversations that can be renamed and deleted
- Automated tests that do not require Ollama

## Running locally

Requires Python 3.12 or newer.

1. Install Ollama (https://ollama.com/download) and download a model:
   ```bash
   ollama pull llama3.2
   ```
2. Create a virtual environment and activate it:
   ```bash
   python -m venv .venv
   source .venv/bin/activate      # Windows: .venv\Scripts\activate
   ```
3. Install the dependencies and prepare the database:
   ```bash
   pip install -r requirements.txt
   python manage.py migrate
   python manage.py createsuperuser
   ```
4. Start the server:
   ```bash
   python manage.py runserver
   ```
5. Add products at http://localhost:8000/admin/ and chat at http://localhost:8000.

## Configuration

Set through environment variables:

| Variable | Default | Purpose |
|---|---|---|
| `OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama address |
| `OLLAMA_MODEL` | `llama3.2` | Model to use (for example `qwen2.5`, `gemma3`) |
| `OLLAMA_TIMEOUT` | `120` | Seconds to wait for a reply |
| `DJANGO_SECRET_KEY` | development key | Set your own outside local use |
| `DJANGO_DEBUG` | `True` | Set to `False` outside local use |

## Tests

```bash
python manage.py test chatbot
```

## Status

Local development project. There is no login on the chat yet, so it is not ready to be exposed to the internet.
