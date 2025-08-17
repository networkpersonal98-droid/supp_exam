# app.py
import os
from flask import Flask, render_template, request, redirect, url_for, send_from_directory, abort, flash
from werkzeug.utils import secure_filename
from sqlalchemy import or_
from flask_login import LoginManager, login_user, logout_user, login_required, current_user
from models import db, Exam, Student, ExamStudent, User

ALLOWED_EXTENSIONS = {"pdf", "doc", "docx"}

def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS

app = Flask(__name__)
app.secret_key = "super-secret-key"   # change in production!

# --- Config ---
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///supp_exam.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["UPLOAD_FOLDER"] = os.path.join("static", "uploads")
os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

# --- Init DB ---
db.init_app(app)
with app.app_context():
    db.create_all()
    # create default admin user if not exists
    if not User.query.filter_by(username="admin").first():
        admin = User(username="admin")
        admin.set_password("admin123")  # default password
        db.session.add(admin)
        db.session.commit()

# --- Login Manager ---
login_manager = LoginManager()
login_manager.login_view = "login"
login_manager.init_app(app)

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# ---------- ROUTES ----------

@app.route("/", methods=["GET"])
def timetable():
    q = (request.args.get("q") or "").strip()
    day_filter = (request.args.get("day") or "").strip()
    course_filter = (request.args.get("course") or "").strip()
    has_paper = (request.args.get("has_paper") or "").strip()

    query = Exam.query
    if day_filter:
        query = query.filter(Exam.day == day_filter)
    if course_filter:
        query = query.filter(Exam.course == course_filter)
    if has_paper == "yes":
        query = query.filter(Exam.paper_filename.isnot(None))
    elif has_paper == "no":
        query = query.filter(Exam.paper_filename.is_(None))

    if q:
        query = (query
                 .outerjoin(ExamStudent, ExamStudent.exam_id == Exam.id)
                 .outerjoin(Student, Student.id == ExamStudent.student_id)
                 .filter(
                     or_(
                         Exam.day.ilike(f"%{q}%"),
                         Exam.date.ilike(f"%{q}%"),
                         Exam.time.ilike(f"%{q}%"),
                         Exam.course.ilike(f"%{q}%"),
                         Student.name.ilike(f"%{q}%")
                     )
                 )
                 .distinct()
                )
    exams = query.order_by(Exam.date, Exam.time, Exam.course).all()
    days = [row[0] for row in db.session.query(Exam.day).distinct().order_by(Exam.day).all()]
    courses = [row[0] for row in db.session.query(Exam.course).distinct().order_by(Exam.course).all()]

    return render_template("timetable.html",
                           exams=exams, q=q,
                           day_filter=day_filter,
                           course_filter=course_filter,
                           has_paper=has_paper,
                           days=days, courses=courses)

@app.route("/add", methods=["GET", "POST"])
@login_required
def add_exam():
    if request.method == "POST":
        return _save_exam()
    return render_template("add_edit_exam.html", mode="add", exam=None, students_text="")

@app.route("/edit/<int:exam_id>", methods=["GET", "POST"])
@login_required
def edit_exam(exam_id: int):
    exam = Exam.query.get_or_404(exam_id)
    if request.method == "POST":
        return _save_exam(exam)
    students_text = "\n".join([link.student.name for link in exam.students])
    return render_template("add_edit_exam.html", mode="edit", exam=exam, students_text=students_text)

@app.route("/delete/<int:exam_id>", methods=["POST"])
@login_required
def delete_exam(exam_id: int):
    exam = Exam.query.get_or_404(exam_id)
    if exam.paper_filename:
        try: os.remove(os.path.join(app.config["UPLOAD_FOLDER"], exam.paper_filename))
        except OSError: pass
    ExamStudent.query.filter_by(exam_id=exam.id).delete()
    db.session.delete(exam)
    db.session.commit()
    flash("Exam deleted successfully", "success")
    return redirect(url_for("timetable"))

@app.route("/uploads/<path:filename>")
def uploaded_file(filename: str):
    safe_name = os.path.basename(filename)
    if not safe_name:
        abort(404)
    return send_from_directory(app.config["UPLOAD_FOLDER"], safe_name, as_attachment=False)

# ---------- AUTH ----------
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username").strip()
        password = request.form.get("password").strip()
        user = User.query.filter_by(username=username).first()
        if user and user.check_password(password):
            login_user(user)
            flash("Welcome back!", "success")
            return redirect(url_for("timetable"))
        flash("Invalid username or password", "danger")
    return render_template("login.html")

@app.route("/logout")
@login_required
def logout():
    logout_user()
    flash("Logged out successfully", "info")
    return redirect(url_for("timetable"))

# ---------- HELPERS ----------
def _save_exam(exam: Exam | None = None):
    day = (request.form.get("day") or "").strip()
    date = (request.form.get("date") or "").strip()
    time = (request.form.get("time") or "").strip()
    course = (request.form.get("course") or "").strip()
    students_raw = request.form.get("students") or ""
    students_lines = [s.strip() for s in students_raw.splitlines() if s.strip()]

    file = request.files.get("paper")
    new_filename = None
    if file and file.filename:
        if allowed_file(file.filename):
            filename = secure_filename(file.filename)
            save_path = os.path.join(app.config["UPLOAD_FOLDER"], filename)
            file.save(save_path)
            new_filename = filename
        else:
            flash("File type not allowed", "danger")
            return redirect(request.url)

    if exam is None:
        exam = Exam(day=day, date=date, time=time, course=course, paper_filename=new_filename)
        db.session.add(exam)
    else:
        exam.day, exam.date, exam.time, exam.course = day, date, time, course
        if new_filename: exam.paper_filename = new_filename

    ExamStudent.query.filter_by(exam_id=exam.id).delete()
    for s_name in students_lines:
        student = Student.query.filter_by(name=s_name).first()
        if not student:
            student = Student(name=s_name)
            db.session.add(student)
            db.session.flush()
        db.session.add(ExamStudent(exam=exam, student=student))

    db.session.commit()
    flash("Exam saved successfully", "success")
    return redirect(url_for("timetable"))

if __name__ == "__main__":
    app.run(debug=True)
