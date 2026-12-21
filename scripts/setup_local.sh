#!/bin/bash
set -e

echo "=== SEAL Platform Local Setup ==="

# Start MongoDB
echo "Starting MongoDB via Docker..."
docker compose -f docker/docker-compose.yml up -d

# Create venv
if [ ! -d ".venv" ]; then
    echo "Creating Python virtual environment..."
    python3 -m venv .venv
fi

echo "Activating virtual environment..."
source .venv/bin/activate

# Install deps
echo "Installing Python dependencies..."
pip install -r requirements.txt

echo "Downloading spaCy model..."
python -m spacy download en_core_web_trf || echo "Warning: spaCy model download failed. Install manually if needed."

# Create upload directory
mkdir -p data/uploads

# Copy env template if .env doesn't exist
if [ ! -f ".env" ]; then
    cp .env.example .env
    echo "Created .env from template. Edit it with your Databricks credentials."
else
    echo ".env already exists, skipping."
fi

echo ""
echo "=== Setup complete ==="
echo "1. Edit .env with your Databricks credentials"
echo "2. Activate venv:  source .venv/bin/activate"
echo "3. Run backend:    python frontend/app.py"
echo "4. Run frontend:   cd frontend && npm run dev"
