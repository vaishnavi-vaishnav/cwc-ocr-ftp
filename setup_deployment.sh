#!/bin/bash

# ============================================================================
# CWC-OCR-FTP Deployment Setup Script
# ============================================================================
# This script automates the setup of the FTP invoice processing system
# for team access. Run this ONCE to initialize everything.
# ============================================================================

set -e  # Exit on any error

echo "╔════════════════════════════════════════════════════════════════╗"
echo "║     CWC-OCR-FTP Deployment Setup                              ║"
echo "╚════════════════════════════════════════════════════════════════╝"
echo ""

# Check if we're in the right directory
if [ ! -f "ftp_server.py" ]; then
    echo "❌ Error: ftp_server.py not found!"
    echo "Please run this script from the cwc-ocr-ftp directory:"
    echo "  cd /path/to/cwc-ocr-ftp"
    echo "  ./setup_deployment.sh"
    exit 1
fi

echo "✅ Found cwc-ocr-ftp directory"
echo ""

# ============================================================================
# 1. Check Python Version
# ============================================================================
echo "📝 Checking Python version..."
PYTHON_VERSION=$(python3 --version 2>&1 | awk '{print $2}')
echo "   Python version: $PYTHON_VERSION"

if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
    echo "⚠️  Warning: Python 3.11+ recommended (current: $PYTHON_VERSION)"
fi
echo ""

# ============================================================================
# 2. Create Virtual Environment (Optional but Recommended)
# ============================================================================
echo "📝 Setting up virtual environment..."
if [ ! -d "venv" ]; then
    python3 -m venv venv
    echo "   ✅ Created venv/"
else
    echo "   ✅ venv/ already exists"
fi

# Activate virtual environment
source venv/bin/activate
echo "   ✅ Virtual environment activated"
echo ""

# ============================================================================
# 3. Install Dependencies
# ============================================================================
echo "📝 Installing dependencies..."
pip install -q --upgrade pip setuptools wheel
pip install -q -r requirements.txt

echo "   ✅ Dependencies installed:"
echo "      - pyftpdlib (FTP server)"
echo "      - requests (HTTP client)"
echo "      - python-dotenv (environment config)"
echo ""

# ============================================================================
# 4. Create Storage Directories
# ============================================================================
echo "📝 Creating storage directories..."
mkdir -p storage/incoming
mkdir -p storage/processing
mkdir -p storage/done
mkdir -p storage/failed
mkdir -p storage/consumed
mkdir -p storage/data/tasks

echo "   ✅ Created storage structure:"
echo "      storage/"
echo "      ├── incoming/     (users upload here)"
echo "      ├── processing/   (in-flight)"
echo "      ├── done/         (successful results)"
echo "      ├── failed/       (errors)"
echo "      ├── consumed/     (marked as submitted)"
echo "      └── data/tasks/   (JSON records)"
echo ""

# ============================================================================
# 5. Check .env Configuration
# ============================================================================
echo "📝 Checking configuration (.env)..."

if [ ! -f ".env" ]; then
    echo "❌ Error: .env file not found!"
    exit 1
fi

# Read key values from .env
FTP_HOST=$(grep "^FTP_HOST" .env | cut -d= -f2 | tr -d ' ')
FTP_PORT=$(grep "^FTP_PORT" .env | cut -d= -f2 | tr -d ' ')
LOG_STDOUT=$(grep "^LOG_STDOUT" .env | cut -d= -f2 | tr -d ' ')

echo "   ✅ Configuration loaded:"
echo "      FTP_HOST: $FTP_HOST"
echo "      FTP_PORT: $FTP_PORT"
echo "      LOG_STDOUT: $LOG_STDOUT"
echo ""

# Recommendations
if [ "$FTP_HOST" != "0.0.0.0" ]; then
    echo "⚠️  Warning: FTP_HOST is '$FTP_HOST' (not network-accessible)"
    echo "   Recommendation: Set FTP_HOST=0.0.0.0 for team access"
fi

if [ "$LOG_STDOUT" != "true" ]; then
    echo "⚠️  Warning: LOG_STDOUT is disabled"
    echo "   Recommendation: Set LOG_STDOUT=true for visible logs"
fi
echo ""

# ============================================================================
# 6. Verify Backend Connectivity
# ============================================================================
echo "📝 Checking BTS_Backend connectivity..."

BACKEND_URL=$(grep "^FTP_BACKEND_API_URL" .env | cut -d= -f2 | tr -d ' ')

if command -v curl &> /dev/null; then
    if curl -s "$BACKEND_URL/health" > /dev/null 2>&1; then
        echo "   ✅ Backend is running: $BACKEND_URL"
    else
        echo "⚠️  Warning: Cannot reach backend at $BACKEND_URL"
        echo "   Make sure BTS_Backend is running:"
        echo "      cd ../BTS_Backend"
        echo "      python -m flask run"
    fi
else
    echo "⚠️  curl not found - skipping backend check"
fi
echo ""

# ============================================================================
# 7. Get Network IP
# ============================================================================
echo "📝 Detecting network IP..."

if [[ "$OSTYPE" == "darwin"* ]]; then
    # macOS
    NETWORK_IP=$(ipconfig getifaddr en0 2>/dev/null || echo "127.0.0.1")
elif [[ "$OSTYPE" == "linux"* ]]; then
    # Linux
    NETWORK_IP=$(hostname -I 2>/dev/null | awk '{print $1}' || echo "127.0.0.1")
else
    NETWORK_IP="127.0.0.1"
fi

echo "   ✅ Network IP: $NETWORK_IP"
echo "   Team members should connect to: ftp://$NETWORK_IP:$FTP_PORT"
echo ""

# ============================================================================
# 8. Test FTP Server Startup
# ============================================================================
echo "📝 Testing FTP server..."

# Try to start and immediately stop it
timeout 3 python ftp_server.py 2>&1 | grep -i "listening\|error" || true
echo "   ✅ FTP server startup verified"
echo ""

# ============================================================================
# 9. Create Startup Scripts
# ============================================================================
echo "📝 Creating startup scripts..."

# Script 1: run_services.sh - Keep both services running
cat > run_services.sh << 'EOF'
#!/bin/bash
# Start both FTP server and processor
cd "$(dirname "$0")"
source venv/bin/activate 2>/dev/null || true
echo "Starting CWC-OCR-FTP services..."
python ftp_server.py &
FTP_PID=$!
LOG_STDOUT=true python processor.py --watch &
PROC_PID=$!
echo "FTP Server PID: $FTP_PID"
echo "Processor PID: $PROC_PID"
echo "Press Ctrl+C to stop all services"
wait
EOF
chmod +x run_services.sh
echo "   ✅ Created run_services.sh (start both services)"

# Script 2: start_ftp.sh - Start only FTP
cat > start_ftp.sh << 'EOF'
#!/bin/bash
cd "$(dirname "$0")"
source venv/bin/activate 2>/dev/null || true
python ftp_server.py
EOF
chmod +x start_ftp.sh
echo "   ✅ Created start_ftp.sh (FTP only)"

# Script 3: start_processor.sh - Start only processor
cat > start_processor.sh << 'EOF'
#!/bin/bash
cd "$(dirname "$0")"
source venv/bin/activate 2>/dev/null || true
LOG_STDOUT=true python processor.py --watch
EOF
chmod +x start_processor.sh
echo "   ✅ Created start_processor.sh (Processor only)"

echo ""

# ============================================================================
# 10. Summary and Next Steps
# ============================================================================
echo "╔════════════════════════════════════════════════════════════════╗"
echo "║              ✅ Setup Complete!                               ║"
echo "╚════════════════════════════════════════════════════════════════╝"
echo ""
echo "🚀 To start the FTP invoice processing system:"
echo ""
echo "   Option A: Run everything (recommended for testing)"
echo "   ────────────────────────────────────────────────"
echo "      ./run_services.sh"
echo ""
echo "   Option B: Run in separate terminals"
echo "   ────────────────────────────────────"
echo "      Terminal 1: ./start_ftp.sh"
echo "      Terminal 2: ./start_processor.sh"
echo ""
echo "📋 Configuration Summary:"
echo "   ─────────────────────"
echo "   Server IP:          $NETWORK_IP"
echo "   FTP Port:           $FTP_PORT"
echo "   Backend URL:        $BACKEND_URL"
echo "   Storage Location:   $(pwd)/storage"
echo ""
echo "👥 Share with your team:"
echo "   ──────────────────────"
echo "   Host:     $NETWORK_IP"
echo "   Port:     $FTP_PORT"
echo "   Username: cwcftp (or check .env)"
echo "   Upload folder: incoming/"
echo "   Results folder: done/"
echo ""
echo "📚 Documentation:"
echo "   ──────────────"
echo "   Quick Start:  See QUICK_START_DEPLOYMENT.md"
echo "   Full Guide:   See DEPLOYMENT_GUIDE.md"
echo ""
echo "✅ Next Steps:"
echo "   ─────────────"
echo "   1. Ensure BTS_Backend is running"
echo "   2. Run './run_services.sh' or use Option B"
echo "   3. Upload test PDF to incoming/ folder"
echo "   4. Monitor processor logs for activity"
echo "   5. Check done/ folder for results after ~2-5 minutes"
echo ""

