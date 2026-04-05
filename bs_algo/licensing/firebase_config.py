"""Firebase project configuration — public config only, no secrets."""

FIREBASE_API_KEY = "AIzaSyA-JN95S471AEACsVjqEgDxGmYtVz3yzbI"
FIREBASE_PROJECT_ID = "bs-algo-trader"
FIREBASE_AUTH_DOMAIN = "bs-algo-trader.firebaseapp.com"

# Firebase Auth REST API endpoints
AUTH_SIGN_UP_URL = f"https://identitytoolkit.googleapis.com/v1/accounts:signUp?key={FIREBASE_API_KEY}"
AUTH_SIGN_IN_URL = f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={FIREBASE_API_KEY}"
AUTH_REFRESH_URL = f"https://securetoken.googleapis.com/v1/token?key={FIREBASE_API_KEY}"

# Firestore REST API base
FIRESTORE_BASE_URL = f"https://firestore.googleapis.com/v1/projects/{FIREBASE_PROJECT_ID}/databases/(default)/documents"
