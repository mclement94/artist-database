FROM python:3.9-slim

WORKDIR /app

# Install system dependencies for Playwright, image processing, etc.
RUN apt-get update && apt-get install -y \
    libpq-dev \
    gcc \
    libglib2.0-0 \
    libnss3 \
    libatk-bridge2.0-0 \
    libdrm2 \
    libxkbcommon0 \
    libxcomposite1 \
    libxdamage1 \
    libxrandr2 \
    libgbm1 \
    libxss1 \
    libasound2 \
    libgtk-3-0 \
    libx11-xcb1 \
    libxcb-dri3-0 \
    libxcb1 \
    libatk1.0-0 \
    libcairo-gobject2 \
    libpango-1.0-0 \
    libcairo2 \
    libdbus-1-3 \
    libnspr4 \
    libcups2 \
    libexpat1 \
    libx11-6 \
    libxext6 \
    libatspi2.0-0 \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements and install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Set Playwright browsers path
ENV PLAYWRIGHT_BROWSERS_PATH=/app/browsers
RUN mkdir -p /app/browsers

# Install Playwright browsers (needed for PDF generation)
RUN playwright install chromium

# Copy application code
COPY . .

# Expose port 5000 for the Flask app
EXPOSE 5000

# Run the Flask app
CMD ["python", "app.py"]
