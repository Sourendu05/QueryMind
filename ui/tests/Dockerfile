# Clicks through the real page in Chromium. The two versions must stay the same.
FROM mcr.microsoft.com/playwright/python:v1.66.1-noble
RUN pip install --no-cache-dir playwright==1.66.1 pytest==9.2.0
WORKDIR /tests
COPY test_page.py .
USER pwuser
CMD ["pytest", "-v", "-p", "no:cacheprovider"]
