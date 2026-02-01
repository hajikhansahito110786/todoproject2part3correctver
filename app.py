from fastapi import FastAPI, HTTPException, Request, Header
from pydantic import BaseModel
from fastapi.middleware.cors import CORSMiddleware
import uvicorn
import json
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from sqlmodel import Field, Session, SQLModel, create_engine, select
import os
from dotenv import load_dotenv
import time
import hashlib
from contextlib import asynccontextmanager
import google.generativeai as genai
import asyncio

# Load environment variables
load_dotenv()

# ========== AI CONFIGURATION ==========
# Configure Google Gemini AI
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY")
AI_MODEL = None
SUPPORTED_MODELS = []
MODEL_NAME = None
async def initialize_ai():
    """Initialize AI and detect supported models"""
    global AI_MODEL, SUPPORTED_MODELS, MODEL_NAME
    
    if not GOOGLE_API_KEY:
        print("⚠️ GOOGLE_API_KEY not found in environment variables")
        return
    
    try:
        print("🔄 Initializing Google Gemini AI...")
        genai.configure(api_key=GOOGLE_API_KEY)
        
        # Try to list available models
        try:
            models = genai.list_models()
            SUPPORTED_MODELS = [model.name for model in models]
            print(f"✅ Found {len(SUPPORTED_MODELS)} total models")
            
            # Filter to only models that support generateContent
            generate_content_models = []
            for model in models:
                if hasattr(model, 'supported_generation_methods'):
                    if 'generateContent' in model.supported_generation_methods:
                        generate_content_models.append(model.name)
            
            SUPPORTED_MODELS = generate_content_models
            print(f"✅ {len(SUPPORTED_MODELS)} models support generateContent")
            
            if SUPPORTED_MODELS:
                print(f"📋 Available chat models: {SUPPORTED_MODELS}")
            
            # Prioritize these CHAT models in order (ones that definitely support generateContent)
            chat_model_priority = [
                "models/gemini-2.5-pro-preview-tts",  # Latest pro with TTS
                "models/gemini-2.5-pro",  # Latest pro
                "models/gemini-2.5-flash-preview-09-2025",  # Latest flash
                "models/gemini-2.5-flash",  # Stable flash
                "models/gemini-2.0-flash-exp",  # Experimental flash
                "models/gemini-2.0-flash",  # Stable flash
                "models/gemini-2.0-flash-lite",  # Lite version
                "models/gemini-pro-latest",  # Latest pro
                "models/gemini-flash-latest",  # Latest flash
                "models/gemini-1.5-pro",  # Older but reliable
                "models/gemini-1.5-flash",  # Fast version
                "models/gemini-pro",  # Standard
                "models/gemini-flash-lite-latest",  # Lite version
                "models/gemini-2.5-flash-lite",  # Lite version
                "models/gemini-3-pro-preview",  # Newest preview
                "models/gemini-3-flash-preview",  # Newest flash preview
            ]
            
            # Find the best available chat model
            MODEL_NAME = None
            for model in chat_model_priority:
                if model in SUPPORTED_MODELS:
                    MODEL_NAME = model
                    break
            
            # If no priority model found, use the first available generateContent model
            if not MODEL_NAME and SUPPORTED_MODELS:
                MODEL_NAME = SUPPORTED_MODELS[0]
            
            if MODEL_NAME:
                AI_MODEL = genai.GenerativeModel(MODEL_NAME)
                print(f"✅ Selected chat model: {MODEL_NAME}")
                
                # Test the model with a simple query
                try:
                    test_response = await AI_MODEL.generate_content_async("Hello")
                    print(f"✅ Model test successful: '{test_response.text[:50]}...'")
                except Exception as test_error:
                    print(f"⚠️ Model test failed: {test_error}")
                    # Try to find another working model
                    AI_MODEL = None
                    MODEL_NAME = None
            else:
                print("⚠️ No chat/generateContent models found")
                AI_MODEL = None
                
        except Exception as e:
            print(f"⚠️ Could not list models: {e}")
            # Try default models
            default_models = [
                "models/gemini-2.0-flash",
                "models/gemini-1.5-pro",
                "models/gemini-pro"
            ]
            
            for model_name in default_models:
                try:
                    MODEL_NAME = model_name
                    AI_MODEL = genai.GenerativeModel(model_name)
                    # Test it
                    test_response = await AI_MODEL.generate_content_async("Hello")
                    print(f"✅ Using fallback model {model_name}: '{test_response.text[:50]}...'")
                    break
                except Exception as model_error:
                    print(f"❌ Model {model_name} failed: {model_error}")
                    continue
            
            if not AI_MODEL:
                print("❌ All model attempts failed")
        
    except Exception as e:
        print(f"❌ Error initializing AI: {e}")
        AI_MODEL = None

# Database configuration
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./student_chat.db")

# Add SSL mode if using Neon PostgreSQL
if "neon.tech" in DATABASE_URL and "sslmode" not in DATABASE_URL:
    DATABASE_URL += "?sslmode=require"

engine = create_engine(DATABASE_URL, echo=False, pool_pre_ping=True)

# ========== DATABASE MODELS ==========
class StudentBase(SQLModel):
    name: str = Field(index=True)
    email: str = Field(unique=True, index=True)
    created_by: Optional[str] = None
    updated_by: Optional[str] = None
    last_ip_address: Optional[str] = None
    last_user_agent: Optional[str] = None

class Student(StudentBase, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class TodoBase(SQLModel):
    title: str = Field(index=True)
    description: Optional[str] = None
    priority: str = Field(default="medium")
    status: str = Field(default="todo")
    due_date: Optional[datetime] = None
    student_id: Optional[int] = Field(default=None, foreign_key="student.id")
    created_by: Optional[str] = None
    updated_by: Optional[str] = None
    last_ip_address: Optional[str] = None
    last_user_agent: Optional[str] = None
    completed_at: Optional[datetime] = None

class Todo(TodoBase, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class AuditLogBase(SQLModel):
    action: str = Field(index=True)
    resource_type: str = Field(index=True)
    resource_id: Optional[int] = None
    details: Optional[str] = None
    user_id: Optional[str] = None
    ip_address: Optional[str] = None
    user_agent: Optional[str] = None
    computer_name: Optional[str] = None

class AuditLog(AuditLogBase, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

# ========== LIFECYCLE MANAGER ==========
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan for startup and shutdown"""
    print("\n" + "="*70)
    print("🚀 STUDENT MANAGEMENT CHAT BACKEND v5.0")
    print("🤖 FEATURE: Auto Model Detection")
    print("🔧 FIX: AI Model Compatibility Check")
    print("="*70)
    
    # Create tables on startup
    SQLModel.metadata.create_all(engine)
    print("✅ Database initialized")
    
    # Initialize AI asynchronously
    await initialize_ai()
    
    if AI_MODEL:
        print(f"✅ AI Service: Google Gemini ({MODEL_NAME})")
    else:
        print("⚠️ AI Service: Disabled - Using smart fallback")
    
    print("✅ Ready to accept requests")
    print("="*70)
    
    yield
    
    print("\n" + "="*70)
    print("🛑 Shutting down backend...")
    print("="*70)

# ========== HELPER FUNCTIONS ==========
def get_client_info(request: Request) -> dict:
    """Extract client information from request"""
    client_ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent", "unknown")
    
    fingerprint_data = f"{client_ip}-{user_agent}"
    client_id = hashlib.md5(fingerprint_data.encode()).hexdigest()[:12]
    
    return {
        "ip_address": client_ip,
        "user_agent": user_agent,
        "computer_name": f"client-{client_id}",
        "timestamp": datetime.now(timezone.utc)
    }

def get_user_email_from_request(request: Request) -> str:
    """Extract user email from request headers"""
    user_email = request.headers.get("x-user-email", "")
    
    if not user_email:
        client_info = get_client_info(request)
        user_email = f"anonymous@{client_info['computer_name']}"
    
    return user_email

def log_audit_action(
    action: str,
    resource_type: str,
    resource_id: Optional[int] = None,
    details: Optional[str] = None,
    user_id: Optional[str] = None,
    request: Optional[Request] = None
):
    """Log an action to audit trail"""
    try:
        client_info = get_client_info(request) if request else {
            "ip_address": "system",
            "user_agent": "system",
            "computer_name": "system",
            "timestamp": datetime.now(timezone.utc)
        }
        
        with Session(engine) as session:
            audit_log = AuditLog(
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                details=details,
                user_id=user_id,
                ip_address=client_info["ip_address"],
                user_agent=client_info["user_agent"],
                computer_name=client_info["computer_name"]
            )
            session.add(audit_log)
            session.commit()
            
            print(f"[AUDIT] {action} on {resource_type}:{resource_id}")
            
    except Exception as e:
        print(f"[AUDIT ERROR] Failed to log action: {e}")

def get_system_context() -> str:
    """Get current system context for AI"""
    try:
        with Session(engine) as session:
            # Get student count
            students = session.exec(select(Student)).all()
            student_count = len(students)
            
            # Get todo counts
            todos = session.exec(select(Todo)).all()
            todo_count = len(todos)
            
            # Get todos by status
            status_counts = {}
            priority_counts = {}
            for todo in todos:
                status_counts[todo.status] = status_counts.get(todo.status, 0) + 1
                priority_counts[todo.priority] = priority_counts.get(todo.priority, 0) + 1
            
            context = f"""Current System State:
- Total Students: {student_count}
- Total Todos: {todo_count}
- Todos by Status: {json.dumps(status_counts)}
- Todos by Priority: {json.dumps(priority_counts)}

Available Commands:
- List students: "show students", "list all students"
- List todos: "show todos", "list all todos"
- Create student: "add student John Doe john@example.com"
- Create todo: "add todo Complete project description:Finish the project priority:high"
- Update todo: "mark todo 1 as done", "change todo 2 priority to low"
- Get help: "help", "what can you do"
- System info: "status", "system info"

Data Format:
- Student: id, name, email, created_at
- Todo: id, title, description, priority, status, due_date, student_id"""
            
            return context
            
    except Exception as e:
        print(f"Error getting system context: {e}")
        return "System context unavailable."

def handle_direct_command(user_message: str) -> str:
    """Handle direct commands without AI"""
    user_msg = user_message.lower().strip()
    
    with Session(engine) as session:
        # LIST STUDENTS command
        if any(cmd in user_msg for cmd in ["list students", "show students", "get students", "all students", "students list"]):
            students = session.exec(select(Student)).all()
            if not students:
                return "📋 **Students List:**\nNo students found in the database."
            
            student_list = []
            for s in students:
                student_info = f"**{s.id}. {s.name}**"
                student_info += f"\n  📧 {s.email}"
                if s.created_at:
                    student_info += f"\n  📅 Created: {s.created_at.strftime('%Y-%m-%d')}"
                if s.created_by and "@" in s.created_by:
                    student_info += f"\n  👤 Created by: {s.created_by}"
                student_list.append(student_info)
            
            return f"""📋 **Students List** ({len(students)} students):

{chr(10).join(student_list)}

💡 **Tip:** To add a student, use: "add student [name] [email]" """

        # LIST TODOS command
        elif any(cmd in user_msg for cmd in ["list todos", "show todos", "get todos", "all todos", "todos list"]):
            todos = session.exec(select(Todo)).all()
            if not todos:
                return "✅ **Todos List:**\nNo todos found in the database."
            
            todo_list = []
            for t in todos:
                todo_info = f"**{t.id}. {t.title}**"
                todo_info += f"\n  📊 Status: {t.status.upper()} | Priority: {t.priority}"
                if t.description:
                    todo_info += f"\n  📝 {t.description[:50]}" + ("..." if len(t.description) > 50 else "")
                if t.due_date:
                    todo_info += f"\n  ⏰ Due: {t.due_date.strftime('%Y-%m-%d')}"
                if t.student_id:
                    # Get student name if available
                    student = session.exec(select(Student).where(Student.id == t.student_id)).first()
                    if student:
                        todo_info += f"\n  👤 Assigned to: {student.name} (ID: {t.student_id})"
                    else:
                        todo_info += f"\n  👤 Assigned to Student ID: {t.student_id}"
                todo_list.append(todo_info)
            
            # Status summary
            status_summary = {}
            for todo in todos:
                status_summary[todo.status] = status_summary.get(todo.status, 0) + 1
            
            summary_text = "\n".join([f'• {status.title()}: {count}' for status, count in status_summary.items()])
            
            return f"""✅ **Todos List** ({len(todos)} todos):

{chr(10).join(todo_list)}

**Status Summary:**
{summary_text}

💡 **Tip:** To update a todo, use: "mark todo [id] as done" """

        # COUNT commands
        elif any(cmd in user_msg for cmd in ["how many students", "student count", "total students"]):
            student_count = len(session.exec(select(Student)).all())
            return f"👥 **Student Count:** {student_count} students"

        elif any(cmd in user_msg for cmd in ["how many todos", "todo count", "total todos"]):
            todo_count = len(session.exec(select(Todo)).all())
            return f"✅ **Todo Count:** {todo_count} todos"

        # SYSTEM STATUS command
        elif any(cmd in user_msg for cmd in ["system status", "status", "stats", "dashboard", "system info"]):
            students = session.exec(select(Student)).all()
            todos = session.exec(select(Todo)).all()
            
            student_count = len(students)
            todo_count = len(todos)
            
            # Status breakdown
            status_counts = {}
            for todo in todos:
                status_counts[todo.status] = status_counts.get(todo.status, 0) + 1
            
            # Priority breakdown
            priority_counts = {}
            for todo in todos:
                priority_counts[todo.priority] = priority_counts.get(todo.priority, 0) + 1
            
            # Recent items
            recent_student = students[-1].name if students else "None"
            recent_todo = todos[-1].title if todos else "None"
            
            return f"""📊 **System Dashboard:**

👥 **Students:** {student_count}
✅ **Todos:** {todo_count}

**Todo Status Breakdown:**
{chr(10).join([f'• {status.title()}: {count}' for status, count in status_counts.items()])}

**Priority Breakdown:**
{chr(10).join([f'• {priority.title()}: {count}' for priority, count in priority_counts.items()])}

**Recent Activity:**
• Last student: {recent_student}
• Last todo: {recent_todo}"""

        # HELP command
        elif "help" in user_msg or "what can you do" in user_msg or "commands" in user_msg:
            return """🤖 **Student Management Assistant - Help Guide**

**AVAILABLE COMMANDS:**

📋 **VIEW DATA:**
• "show students" - List all students with details
• "show todos" - List all todos with status
• "system status" - View dashboard with statistics
• "how many students" - Get student count
• "how many todos" - Get todo count

➕ **CREATE ITEMS:**
• "add student [name] [email]" - Add new student
• "add todo [title]" - Add new todo
• Example: "add student John Doe john@example.com"

🔄 **UPDATE ITEMS:**
• "mark todo [id] as done" - Mark todo as completed
• "mark todo [id] as pending" - Mark todo as pending
• "change todo [id] priority to high" - Update priority

📊 **EXAMPLES:**
• "List all students with their emails"
• "Show me todos with high priority"
• "What's the current system status?"
• "How many pending todos are there?"

❓ **Need specific help?** Just ask your question naturally!"""

        # GREETINGS
        elif any(greet in user_msg for greet in ["hello", "hi", "hey", "greetings"]):
            return "👋 Hello! I'm your Student Management Assistant. I can help you manage students and todos. Type **'help'** to see all available commands!"

        # THANKS
        elif any(thanks in user_msg for thanks in ["thank", "thanks", "appreciate"]):
            return "🙏 You're welcome! Happy to help. Let me know if you need anything else!"

        # DEFAULT response
        else:
            return f"""🤖 I understand you said: "{user_message}"

I'm here to help you manage students and todos. Here are some things you can ask me:

📋 **Quick Actions:**
• **"Show students"** - View all students
• **"Show todos"** - View all todos  
• **"System status"** - See dashboard
• **"Help"** - See all commands

💡 **Try these examples:**
- "How many students are there?"
- "List all todos with high priority"
- "What's the current system status?"
- "Show me students created recently"

❓ **Not sure what to ask?** Type **"help"** for a complete guide."""

async def process_ai_chat(user_message: str, user_identifier: str) -> str:
    """Process chat message with AI or fallback"""
    print(f"[CHAT] Processing: '{user_message}' from {user_identifier}")
    
    # First try direct command handling (fast response)
    direct_response = handle_direct_command(user_message)
    
    # If it's a direct command that was handled, return immediately
    user_msg_lower = user_message.lower()
    direct_commands = [
        "list students", "show students", "get students", "all students", "students list",
        "list todos", "show todos", "get todos", "all todos", "todos list",
        "how many students", "student count", "total students",
        "how many todos", "todo count", "total todos",
        "system status", "status", "stats", "dashboard", "system info",
        "help", "what can you do", "commands",
        "hello", "hi", "hey", "greetings",
        "thank", "thanks", "appreciate"
    ]
    
    if any(cmd in user_msg_lower for cmd in direct_commands):
        return direct_response
    
    # If not a direct command and AI is available, use AI
    if AI_MODEL:
        try:
            print(f"[AI] Using {MODEL_NAME} for query: '{user_message}'")
            system_context = get_system_context()
            
            prompt = f"""You are a helpful Student Management Assistant. Your job is to help users manage students and todos.

SYSTEM CONTEXT (current data in database):
{system_context}

USER QUERY: "{user_message}"

IMPORTANT INSTRUCTIONS:
1. Be helpful, friendly, and accurate
2. Use the system context above to provide specific information
3. If the user asks to list/show data, provide the actual data from context
4. Format responses clearly with bullet points when listing items
5. Provide summary counts when relevant
6. If suggesting actions, explain how to do them
7. Keep responses concise but informative

Please provide a helpful response to the user's query:"""
            
            response = await AI_MODEL.generate_content_async(prompt)
            ai_response = response.text
            
            # Log successful AI response
            print(f"[AI] Response generated successfully")
            return ai_response
            
        except Exception as e:
            print(f"[AI ERROR] {e}")
            # Fallback to enhanced response with explanation
            return f"""🤖 I understand: "{user_message}"

I tried to use the AI service, but encountered an issue. Here's what I can tell you from the database:

{get_system_context()}

**You can use these direct commands:**
• "show students" - List all students
• "show todos" - List all todos
• "system status" - View dashboard
• "help" - See all commands

💡 **Tip:** For specific queries, try rephrasing or use the direct commands above."""
    
    # If AI is not available, use the enhanced direct response
    return direct_response

# ========== REQUEST MODELS ==========
class ChatRequest(BaseModel):
    message: str
    user_id: Optional[str] = None

class StudentCreate(BaseModel):
    name: str
    email: str

class TodoCreate(BaseModel):
    title: str
    description: Optional[str] = None
    priority: str = "medium"
    status: str = "todo"
    due_date: Optional[datetime] = None
    student_id: Optional[int] = None

class TodoUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    priority: Optional[str] = None
    status: Optional[str] = None
    due_date: Optional[datetime] = None
    student_id: Optional[int] = None
    completed_at: Optional[datetime] = None

# ========== FASTAPI APP ==========
app = FastAPI(lifespan=lifespan, title="Student Management API", version="5.0")

# ========== CORS CONFIGURATION ==========
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:3000/",
        "http://127.0.0.1:3000/"
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
    allow_headers=["*"],
    expose_headers=["*"]
)

# ========== REQUEST LOGGING MIDDLEWARE ==========
@app.middleware("http")
async def log_requests(request: Request, call_next):
    """Log all incoming requests"""
    start_time = time.time()
    
    if request.method == "OPTIONS":
        response = await call_next(request)
        return response
    
    try:
        response = await call_next(request)
    except Exception as e:
        print(f"[ERROR] {request.method} {request.url.path} - {str(e)[:100]}")
        raise
    
    process_time = time.time() - start_time
    print(f"[{request.method}] {request.url.path} - {response.status_code} - {process_time:.2f}s")
    
    return response

# ========== ENDPOINTS ==========
@app.get("/")
async def root():
    """Root endpoint with AI model info"""
    return {
        "message": "Student Management API with AI Chat",
        "version": "5.0",
        "ai": {
            "enabled": AI_MODEL is not None,
            "model": MODEL_NAME,
            "supported_models": SUPPORTED_MODELS[:5] if SUPPORTED_MODELS else [],
            "total_supported_models": len(SUPPORTED_MODELS) if SUPPORTED_MODELS else 0
        },
        "endpoints": {
            "students": ["GET /students", "POST /students", "GET /students/{id}", "PUT /students/{id}"],
            "todos": ["GET /todos", "POST /todos", "GET /todos/{id}", "PUT /todos/{id}", "DELETE /todos/{id}"],
            "chat": ["POST /chat", "POST /v1/chat"],
            "ai_info": ["GET /ai-models"],
            "health": ["GET /health"]
        }
    }

@app.get("/ai-models")
async def get_ai_models():
    """Get information about available AI models"""
    return {
        "ai_configured": AI_MODEL is not None,
        "current_model": MODEL_NAME,
        "supported_models": SUPPORTED_MODELS,
        "total_models": len(SUPPORTED_MODELS),
        "google_api_key_configured": bool(GOOGLE_API_KEY),
        "timestamp": datetime.now(timezone.utc).isoformat()
    }

@app.post("/chat")
async def chat_endpoint(request: ChatRequest, api_request: Request):
    """Chat endpoint with AI integration"""
    user_msg = request.message.strip()
    
    if not user_msg:
        return {"response": "Please enter a message."}
    
    # Get user info
    client_info = get_client_info(api_request)
    user_email = get_user_email_from_request(api_request)
    user_identifier = user_email if "@" in user_email and "." in user_email else f"{client_info['computer_name']}@{client_info['ip_address']}"
    
    print(f"[CHAT] User: {user_identifier[:20]}... | Query: '{user_msg}'")
    
    # Process with AI or fallback
    ai_response = await process_ai_chat(user_msg, user_identifier)
    
    # Log the chat interaction
    log_audit_action(
        action="CHAT_QUERY",
        resource_type="chat",
        details=f"User asked: '{user_msg}' (AI: {AI_MODEL is not None})",
        user_id=user_identifier,
        request=api_request
    )
    
    return {"response": ai_response}

@app.post("/v1/chat")
async def v1_chat(request: ChatRequest, api_request: Request):
    """v1 endpoint for frontend compatibility"""
    return await chat_endpoint(request, api_request)

@app.get("/health")
async def health():
    """Health check with AI status"""
    with Session(engine) as session:
        student_count = len(session.exec(select(Student)).all())
        todo_count = len(session.exec(select(Todo)).all())
        audit_count = len(session.exec(select(AuditLog)).all())
    
    return {
        "status": "healthy",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "ai_service": {
            "enabled": AI_MODEL is not None,
            "model": MODEL_NAME,
            "status": "active" if AI_MODEL else "disabled"
        },
        "database": "connected",
        "statistics": {
            "students": student_count,
            "todos": todo_count,
            "audit_logs": audit_count
        }
    }

# ========== STUDENT ENDPOINTS ==========
@app.get("/students")
async def list_students():
    """List all students"""
    with Session(engine) as session:
        students = session.exec(select(Student)).all()
        return [
            {
                "id": s.id,
                "name": s.name,
                "email": s.email,
                "created_at": s.created_at,
                "updated_at": s.updated_at,
                "created_by": s.created_by,
                "updated_by": s.updated_by
            }
            for s in students
        ]

@app.post("/students")
async def create_student(
    request: StudentCreate, 
    api_request: Request,
    x_user_email: Optional[str] = Header(None, alias="x-user-email")
):
    """Create a new student"""
    user_email = x_user_email or get_user_email_from_request(api_request)
    client_info = get_client_info(api_request)
    user_identifier = user_email if "@" in user_email and "." in user_email else f"{client_info['computer_name']}@{client_info['ip_address']}"
    
    with Session(engine) as session:
        # Check if email exists
        existing = session.exec(select(Student).where(Student.email == request.email)).first()
        if existing:
            raise HTTPException(status_code=400, detail="Email already exists")
        
        student = Student(
            name=request.name,
            email=request.email,
            created_by=user_identifier,
            updated_by=user_identifier,
            last_ip_address=client_info["ip_address"],
            last_user_agent=client_info["user_agent"]
        )
        
        session.add(student)
        session.commit()
        session.refresh(student)
        
        # Log action
        log_audit_action(
            action="CREATE_STUDENT",
            resource_type="student",
            resource_id=student.id,
            details=f"Created student: {request.name} ({request.email})",
            user_id=user_identifier,
            request=api_request
        )
        
        return {
            "id": student.id,
            "name": student.name,
            "email": student.email,
            "created_at": student.created_at,
            "created_by": student.created_by
        }

# ========== TODO ENDPOINTS ==========
@app.get("/todos")
async def list_todos():
    """List all todos"""
    with Session(engine) as session:
        todos = session.exec(select(Todo)).all()
        return [
            {
                "id": t.id,
                "title": t.title,
                "description": t.description,
                "priority": t.priority,
                "status": t.status,
                "due_date": t.due_date,
                "student_id": t.student_id,
                "created_at": t.created_at,
                "updated_at": t.updated_at,
                "completed_at": t.completed_at,
                "created_by": t.created_by,
                "updated_by": t.updated_by
            }
            for t in todos
        ]

@app.post("/todos")
async def create_todo(
    request: TodoCreate, 
    api_request: Request,
    x_user_email: Optional[str] = Header(None, alias="x-user-email")
):
    """Create a new todo"""
    user_email = x_user_email or get_user_email_from_request(api_request)
    client_info = get_client_info(api_request)
    user_identifier = user_email if "@" in user_email and "." in user_email else f"{client_info['computer_name']}@{client_info['ip_address']}"
    
    with Session(engine) as session:
        todo = Todo(
            title=request.title,
            description=request.description,
            priority=request.priority.lower(),
            status=request.status.lower(),
            due_date=request.due_date,
            student_id=request.student_id,
            created_by=user_identifier,
            updated_by=user_identifier,
            last_ip_address=client_info["ip_address"],
            last_user_agent=client_info["user_agent"]
        )
        
        session.add(todo)
        session.commit()
        session.refresh(todo)
        
        # Log action
        log_audit_action(
            action="CREATE_TODO",
            resource_type="todo",
            resource_id=todo.id,
            details=f"Created todo: {request.title}",
            user_id=user_identifier,
            request=api_request
        )
        
        return {
            "id": todo.id,
            "title": todo.title,
            "description": todo.description,
            "priority": todo.priority,
            "status": todo.status,
            "created_at": todo.created_at,
            "created_by": todo.created_by
        }

# ========== TEST AI ENDPOINT ==========
@app.get("/test-ai")
async def test_ai():
    """Test if AI is working properly"""
    if not AI_MODEL:
        return {
            "status": "ai_disabled",
            "message": "AI is not configured or initialization failed",
            "google_api_key": "present" if GOOGLE_API_KEY else "missing",
            "supported_models": SUPPORTED_MODELS
        }
    
    try:
        # Simple test query
        test_prompt = "Hello, are you working? Please respond with 'AI is working correctly' if you can read this."
        response = await AI_MODEL.generate_content_async(test_prompt)
        
        return {
            "status": "ai_working",
            "model": MODEL_NAME,
            "response": response.text,
            "test_prompt": test_prompt,
            "supported_models": SUPPORTED_MODELS[:10],  # First 10 models
            "total_models": len(SUPPORTED_MODELS)
        }
    except Exception as e:
        return {
            "status": "ai_error",
            "model": MODEL_NAME,
            "error": str(e),
            "supported_models": SUPPORTED_MODELS,
            "message": "AI model is configured but encountered an error"
        }

# ========== RUN APPLICATION ==========
if __name__ == "__main__":
    print("\n" + "="*70)
    print("🚀 Student Management API with AI Chat")
    print("="*70)
    print(f"🔑 API Key: {'✅ Present' if GOOGLE_API_KEY else '❌ Missing'}")
    print("🌐 Server: http://localhost:8000")
    print("="*70)
    print("📋 **Available Endpoints:**")
    print("  • GET  /              - API info with AI status")
    print("  • GET  /ai-models     - List supported AI models")
    print("  • GET  /test-ai       - Test AI connection")
    print("  • POST /chat          - Chat with AI assistant")
    print("  • GET  /students      - List students")
    print("  • POST /students      - Create student")
    print("  • GET  /todos         - List todos")
    print("  • POST /todos         - Create todo")
    print("  • GET  /health        - Health check")
    print("="*70)
    
    uvicorn.run(app, host="0.0.0.0", port=8000, log_level="info")