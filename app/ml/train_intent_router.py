from pathlib import Path
import joblib
from sklearn.calibration import CalibratedClassifierCV
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import classification_report, confusion_matrix
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.svm import LinearSVC

MODEL_PATH = Path(__file__).resolve().parent / "intent_model.joblib"

# Starter dataset (80 samples: 20 per class, English + Roman Urdu mix)
DATASET = [
    # --- @Developer ---
    ("Fix this FastAPI WebSocket 403 error", "developer"),
    ("Write a Python function to parse JSON logs", "developer"),
    ("SQLAlchemy migration alembic command kya hai", "developer"),
    ("Debug this NullPointerException in Flutter", "developer"),
    ("Mera JWT token decode nahi ho raha code check karo", "developer"),
    ("How do I optimize this SQL join query", "developer"),
    ("Create a REST endpoint for file upload", "developer"),
    ("Refactor this async endpoint for better performance", "developer"),
    ("Python script likh do CSV read karne ke liye", "developer"),
    ("Docker compose container start nahi ho raha error aa raha hai", "developer"),
    ("Explain this traceback NameError user is not defined", "developer"),
    ("Flutter mein WebSocket reconnect logic kaise likhain", "developer"),
    ("Add unit tests using pytest for login route", "developer"),
    ("Database connection refused aa raha hai postgres mein", "developer"),
    ("CORS middleware error browser console mein aa raha hai", "developer"),
    ("Git merge conflict kaise resolve karte hain", "developer"),
    ("Convert this loop into a Python list comprehension", "developer"),
    ("Implement password hashing with bcrypt in FastAPI", "developer"),
    ("API response 500 internal server error de rahi hai", "developer"),
    ("Build a regex to validate Pakistani phone numbers", "developer"),
    # --- @Planner ---
    ("Make a 7 day study schedule for my exams", "planner"),
    ("Break down our FYP backend tasks for this week", "planner"),
    ("Kal ki meeting ke liye agenda bana do", "planner"),
    ("Create a project timeline until final defense", "planner"),
    ("Mujhe evening 5 to 7 ke baad routine plan karni hai", "planner"),
    ("Prioritize these pending features by deadline", "planner"),
    ("Set up a checklist for deployment day", "planner"),
    ("Trip ke 3 din ka itinerary bana do Abbottabad ka", "planner"),
    ("Divide module work between two team members", "planner"),
    ("Plan a daily sprint for building the Flutter UI", "planner"),
    ("Hafte ka task roadmap bana do launch se pehle", "planner"),
    ("Outline milestones for the next two weeks", "planner"),
    ("Organize my tomorrow morning to night schedule", "planner"),
    ("Group BBQ event ke liye budget aur checklist banao", "planner"),
    ("How should I sequence phase 6 and phase 7 tasks", "planner"),
    ("Create a revision timetable for algorithms and ANN", "planner"),
    ("Give me a step by step execution plan for presentation", "planner"),
    ("List action items for tomorrow standup", "planner"),
    ("Schedule reminders for database backup every week", "planner"),
    ("Draft a sprint backlog for chat media sharing", "planner"),
    # --- @Researcher ---
    ("What is the latest accuracy benchmark for BERT vs RoBERTa", "researcher"),
    ("Labeling amount kitna hai attached document mein", "researcher"),
    ("Summarize the key findings of this research paper", "researcher"),
    ("Compare FastAPI vs Django performance metrics", "researcher"),
    ("Search the uploaded PDF for dataset size", "researcher"),
    ("Explain how retrieval augmented generation works", "researcher"),
    ("Find pros and cons of LinearSVC vs Naive Bayes for text", "researcher"),
    ("Is report ke mutabiq total budget kitna hai", "researcher"),
    ("What papers cite Vision Transformers for image classification", "researcher"),
    ("Compare PostgreSQL and MongoDB for real time chat apps", "researcher"),
    ("Look up university rules mentioned in the notice", "researcher"),
    ("Explain TF-IDF mathematical formula with example", "researcher"),
    ("Summarize chapter 3 methodology from my notes", "researcher"),
    ("What are current best practices for JWT expiration", "researcher"),
    ("Is document mein deadline date kya likhi hai", "researcher"),
    ("Investigate why dropout reduces overfitting in neural networks", "researcher"),
    ("Find references for multi agent swarm communication", "researcher"),
    ("Difference between precision recall and F1 score kya hai", "researcher"),
    ("Check the PDF for project evaluation rubric marks", "researcher"),
    ("Analyze market trends for AI messaging apps", "researcher"),
    # --- None (Normal Human Chat) ---
    ("hi", "none"),
    ("hello kaise ho", "none"),
    ("assalam o alaikum", "none"),
    ("kya haal hai bhai", "none"),
    ("kal university aa rahe ho", "none"),
    ("ok done shukriya", "none"),
    ("haan theek hai baat hoti hai", "none"),
    ("good morning everyone", "none"),
    ("main ghar pahunch gaya hun", "none"),
    ("chai peene chalein", "none"),
    ("thanks bro milte hain kal", "none"),
    ("call uthao zara", "none"),
    ("aaj weather acha hai", "none"),
    ("wait 5 minute aata hun", "none"),
    ("sahi hai samajh aa gaya", "none"),
    ("no problem chill karo", "none"),
    ("abhi free hun bolo", "none"),
    ("good night so jao", "none"),
    ("file bhej di hai dekh lo", "none"),
    ("haha bilkul sahi kaha", "none"),
]


def train():
    texts = [text for text, _ in DATASET]
    labels = [label for _, label in DATASET]

    X_train, X_test, y_train, y_test = train_test_split(
        texts, labels, test_size=0.25, random_state=42, stratify=labels
    )

    pipeline = Pipeline(
        [
            (
                "tfidf",
                TfidfVectorizer(
                    lowercase=True,
                    ngram_range=(1, 2),
                    sublinear_tf=True,
                    min_df=1,
                ),
            ),
            (
                "clf",
                CalibratedClassifierCV(
                    LinearSVC(class_weight="balanced", random_state=42),
                    cv=3,
                ),
            ),
        ]
    )

    pipeline.fit(X_train, y_train)

    y_pred = pipeline.predict(X_test)
    print("\n=== Classification Report ===")
    print(classification_report(y_test, y_pred, zero_division=0))

    print("=== Confusion Matrix (labels order:", list(pipeline.classes_), ") ===")
    print(confusion_matrix(y_test, y_pred, labels=pipeline.classes_))

    # Refit on full starter dataset before saving
    pipeline.fit(texts, labels)
    joblib.dump(pipeline, MODEL_PATH)
    print(f"\nModel saved to: {MODEL_PATH}")

    # Quick smoke test on unseen sentences
    samples = [
        "python code mein syntax error fix kar do",
        "is week ke liye task roadmap bana do",
        "pdf ke mutabiq total fee kitni hai",
        "oye aaj class hai kya",
    ]
    print("\n=== Sample Predictions ===")
    for s in samples:
        probs = pipeline.predict_proba([s])[0]
        idx = probs.argmax()
        print(f"  '{s}' -> {pipeline.classes_[idx]} ({probs[idx]:.2f})")


if __name__ == "__main__":
    train()
