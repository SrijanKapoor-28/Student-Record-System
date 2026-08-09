from flask import Flask, render_template, request, session, redirect, url_for
import json
import os
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

app = Flask(__name__)
app.secret_key = 'super_secret_key_for_flask'

@app.route("/")
def login():
    return render_template('login.html')

@app.route("/create-account")
def create_account():
    return render_template("createaccount.html")

@app.route("/save-user", methods=['POST'])
def save_user():

    name = request.form.get('name')
    email = request.form.get('email')
    password = request.form.get('password')

    with open("static/idpass.json") as file:
        users = json.load(file)

    # first check all users
    for user in users.values():

        if user["id"] == email:
            return "User already exists"

    # add new user AFTER loop finishes
    users[name] = {
        "id": email,
        "pass": password
    }

    # save file
    with open("static/idpass.json", "w") as file:
        json.dump(users, file, indent=4)

    return render_template("login.html")
        
        

@app.route("/submit-form",methods=['GET','POST'])
def home():
    if request.method=="POST":
        email=request.form.get('email')
        password=request.form.get('password')

        with open("static/idpass.json")as file:
            users=json.load(file)

        for user in users.values():
            if user["id"] == email and user["pass"] == password:
                session['user_email'] = email
                return render_template("entermarks.html")
                
        return render_template("login.html", error="Invalid User id or Password.")
    return render_template("login.html")

@app.route("/sendmarks", methods=['GET','POST'])
def entermarks():
    user_email = session.get('user_email')
    if not user_email:
        return redirect(url_for('login'))
        
    if request.method=="POST":
        math = float(request.form.get('math'))
        english = float(request.form.get('english'))
        chemistry = float(request.form.get('chemistry'))
        physics = float(request.form.get('physics'))
        student_name = request.form.get('student_name', 'Unknown').capitalize()
        roll_no = request.form.get('roll_no', 'N/A')
        
        total_marks = math + english + chemistry + physics
        avg = total_marks / 4.0
        
        safe_email = user_email.replace('@', '_').replace('.', '_')
        user_folder = os.path.join('static', safe_email)
        if not os.path.exists(user_folder):
            os.makedirs(user_folder)
            
#  saving data to json accoring to which user has loggedin
        marks_file = os.path.join(user_folder, "students_marks.json")
        if os.path.exists(marks_file):
            try:
                with open(marks_file, "r") as f:
                    user_marks = json.load(f)
            except json.JSONDecodeError:
                user_marks = []
        else:
            user_marks = []
            
        if not isinstance(user_marks, list):
            user_marks = []
            
        # Check roll number uniqueness and discard if mismatch
        name_mismatch = False
        for record in user_marks:
            if record['roll_no'] == roll_no:
                if record['name'].lower() != student_name.lower():
                    name_mismatch = True
                break
                
        if name_mismatch:
            return render_template("entermarks.html", error="Name does not match the registered Roll Number.")
            
        user_marks.append({
            "name": student_name,
            "roll_no": roll_no,
            "math": math,
            "english": english,
            "chemistry": chemistry,
            "physics": physics,
            "total": total_marks,
            "avg": round(avg, 1)
        })
        
        with open(marks_file, "w") as f:
            json.dump(user_marks, f, indent=4)
            
        recent_records = {}
        all_students = []
        seen_rolls = set()
        for record in user_marks:
            recent_records[record['roll_no']] = record
            if record['roll_no'] not in seen_rolls:
                all_students.append({'name': record['name'], 'roll_no': record['roll_no']})
                seen_rolls.add(record['roll_no'])
                
        unique_latest_records = list(recent_records.values())
        top_performers = sorted(unique_latest_records, key=lambda x: x.get('total', 0), reverse=True)[:5]
        
        # Use pandas and numpy for analysis
        data = {
            'Subject': ['Mathematics', 'English', 'Chemistry', 'Physics'],
            'Marks': [math, english, chemistry, physics]
        }
        df = pd.DataFrame(data)
        
        avg_mark = np.mean(df['Marks'])
        max_mark = np.max(df['Marks'])
        min_mark = np.min(df['Marks'])
        
        max_subject = df.loc[df['Marks'].idxmax()]['Subject']
        min_subject = df.loc[df['Marks'].idxmin()]['Subject']
        
        # Use matplotlib to create analysis plot
        plt.figure(figsize=(6, 4))
        plt.bar(df['Subject'], df['Marks'], color=['#000000', '#515f74', '#188ace', '#3f465c'])
        plt.ylim(0, 100)
        plt.ylabel('Marks (%)')
        plt.title('Student Performance Analysis')
        
        plot_path = f'static/{safe_email}/analysis.png'
        plt.savefig(plot_path)
        plt.close()
        
        return render_template("analysis.html",
                               avg=round(avg_mark, 1),
                               highest=max_mark,
                               lowest=min_mark,
                               max_subject=max_subject,
                               min_subject=min_subject,
                               math=math, english=english, chemistry=chemistry, physics=physics,
                               plot_path=plot_path, top_performers=top_performers, all_students=all_students,
                               latest_name=student_name, latest_roll=roll_no)

    return render_template("entermarks.html") 

@app.route("/analysis")
def analysismarks():
    user_email = session.get('user_email')
    if not user_email:
        return redirect(url_for('login'))
        
    safe_email = user_email.replace('@', '_').replace('.', '_')
    user_folder = os.path.join('static', safe_email)
    marks_file = os.path.join(user_folder, "students_marks.json")
    
    if os.path.exists(marks_file):
        try:
            with open(marks_file, "r") as f:
                user_marks = json.load(f)
        except json.JSONDecodeError:
            user_marks = []
    else:
        user_marks = []
        
    if not isinstance(user_marks, list):
        user_marks = []
    
    if not user_marks:
        return render_template("analysis.html",
                               avg=0, highest=0, lowest=0,
                               max_subject="N/A", min_subject="N/A",
                               math=0, english=0, chemistry=0, physics=0,
                               plot_path="", top_performers=[], all_students=[],
                               latest_name="None", latest_roll="N/A")
                               
    latest = user_marks[-1]
    latest_name = latest.get('name', 'Unknown')
    latest_roll = latest.get('roll_no', 'N/A')
    math = latest.get('math', 0)
    english = latest.get('english', 0)
    chemistry = latest.get('chemistry', 0)
    physics = latest.get('physics', 0)
    
    recent_records = {}
    all_students = []
    seen_rolls = set()
    for record in user_marks:
        recent_records[record['roll_no']] = record
        if record['roll_no'] not in seen_rolls:
            all_students.append({'name': record['name'], 'roll_no': record['roll_no']})
            seen_rolls.add(record['roll_no'])
            
    unique_latest_records = list(recent_records.values())
    top_performers = sorted(unique_latest_records, key=lambda x: x.get('total', 0), reverse=True)[:5]
    
    data = {
        'Subject': ['Mathematics', 'English', 'Chemistry', 'Physics'],
        'Marks': [math, english, chemistry, physics]
    }
    df = pd.DataFrame(data)
    
    avg_mark = np.mean(df['Marks'])
    max_mark = np.max(df['Marks'])
    min_mark = np.min(df['Marks'])
    
    max_subject = df.loc[df['Marks'].idxmax()]['Subject']
    min_subject = df.loc[df['Marks'].idxmin()]['Subject']
    
    plot_path = f'static/{safe_email}/analysis.png'
    
    if not os.path.exists(user_folder):
        os.makedirs(user_folder)
        
    plt.figure(figsize=(6, 4))
    plt.bar(df['Subject'], df['Marks'], color=['#000000', '#515f74', '#188ace', '#3f465c'])
    plt.ylim(0, 100)
    plt.ylabel('Marks (%)')
    plt.title('Student Performance Analysis')
    plt.savefig(plot_path)
    plt.close()
    
    return render_template("analysis.html",
                           avg=round(avg_mark, 1),
                           highest=max_mark,
                           lowest=min_mark,
                           max_subject=max_subject,
                           min_subject=min_subject,
                           math=math, english=english, chemistry=chemistry, physics=physics,
                           plot_path=plot_path, top_performers=top_performers, all_students=all_students,
                           latest_name=latest_name, latest_roll=latest_roll)

@app.route("/class-performance")
def class_performance():
    user_email = session.get('user_email')
    if not user_email:
        return redirect(url_for('login'))
        
    safe_email = user_email.replace('@', '_').replace('.', '_')
    user_folder = os.path.join('static', safe_email)
    marks_file = os.path.join(user_folder, "students_marks.json")
    
    if os.path.exists(marks_file):
        try:
            with open(marks_file, "r") as f:
                all_marks = json.load(f)
        except json.JSONDecodeError:
            all_marks = []
    else:
        all_marks = []
        
    if not isinstance(all_marks, list):
        all_marks = []
        
    if not all_marks:
        return "No data available for class performance. Please add students first."
        
    df = pd.DataFrame(all_marks)
    
    if not os.path.exists(user_folder):
        os.makedirs(user_folder)
        
    # bar chart
    plt.figure(figsize=(6, 4))
    subjects = ['math', 'english', 'chemistry', 'physics']
    avg_marks = [df[subj].mean() for subj in subjects]
    plt.bar(subjects, avg_marks, color=['#000000', '#515f74', '#188ace', '#3f465c'])
    plt.ylim(0, 100)
    plt.ylabel('Average Marks (%)')
    plt.title('Class Average per Subject')
    plt.tight_layout()
    bar_chart = f'static/{safe_email}/class_bar.png'
    plt.savefig(bar_chart)
    plt.close()
    
    # histogram
    plt.figure(figsize=(6, 4))
    plt.hist(df['total'], bins=10, color='#188ace', edgecolor='black')
    plt.xlabel('Total Marks')
    plt.ylabel('Number of Students')
    plt.title('Distribution of Total Marks')
    plt.tight_layout()
    hist_chart = f'static/{safe_email}/class_hist.png'
    plt.savefig(hist_chart)
    plt.close()
    
    # pie chart
    plt.figure(figsize=(6, 4))
    conditions = [
        (df['avg'] >= 90),
        (df['avg'] >= 75) & (df['avg'] < 90),
        (df['avg'] >= 60) & (df['avg'] < 75),
        (df['avg'] < 60)
    ]
    choices = ['A (>=90%)', 'B (75-89%)', 'C (60-74%)', 'Fail (<60%)']
    df['grade'] = np.select(conditions, choices, default='Unknown')
    grade_counts = df['grade'].value_counts()
    
    plt.pie(grade_counts, labels=grade_counts.index, autopct='%1.1f%%', startangle=140, colors=['#000000', '#515f74', '#188ace', '#c6c6cd'])
    plt.title('Class Grades Distribution')
    plt.tight_layout()
    pie_chart = f'static/{safe_email}/class_pie.png'
    plt.savefig(pie_chart)
    plt.close()
    
    return render_template("class_performance.html", 
                           bar_chart=bar_chart,
                           hist_chart=hist_chart,
                           pie_chart=pie_chart,
                           total_students=df['roll_no'].nunique(),
                           class_avg=round(df['avg'].mean(), 1))

@app.route("/student/<roll_no>")
def student_detail(roll_no):
    user_email = session.get('user_email')
    if not user_email:
        return redirect(url_for('login'))

    safe_email = user_email.replace('@', '_').replace('.', '_')
    user_folder = os.path.join('static', safe_email)
    marks_file = os.path.join(user_folder, "students_marks.json")

    if os.path.exists(marks_file):
        try:
            with open(marks_file, "r") as f:
                all_marks = json.load(f)
        except json.JSONDecodeError:
            all_marks = []
    else:
        all_marks = []

    if not isinstance(all_marks, list):
        all_marks = []

    # Filter all entries for this roll number
    student_records = [r for r in all_marks if str(r.get('roll_no', '')) == roll_no]

    if not student_records:
        return redirect(url_for('analysismarks'))

    student_name = student_records[0].get('name', 'Unknown')

    # Per-student aggregate stats
    subjects = ['math', 'english', 'chemistry', 'physics']
    subject_labels = ['Mathematics', 'English', 'Chemistry', 'Physics']
    avg_per_subject = {s: round(sum(r.get(s, 0) for r in student_records) / len(student_records), 1) for s in subjects}
    best_record = max(student_records, key=lambda x: x.get('total', 0))
    overall_avg = round(sum(r.get('avg', 0) for r in student_records) / len(student_records), 1)

    if not os.path.exists(user_folder):
        os.makedirs(user_folder)

    # --- Chart 1: Subject averages bar chart ---
    fig, ax = plt.subplots(figsize=(6, 4))
    colors = ['#000000', '#515f74', '#188ace', '#3f465c']
    avgs = [avg_per_subject[s] for s in subjects]
    bars = ax.bar(subject_labels, avgs, color=colors, width=0.5)
    ax.set_ylim(0, 100)
    ax.set_ylabel('Average Marks (%)', fontsize=10)
    ax.set_title(f'Subject Averages — {student_name}', fontsize=11, fontweight='bold')
    for bar, val in zip(bars, avgs):
        ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 1.5,
                f'{val}%', ha='center', va='bottom', fontsize=9, fontweight='bold')
    ax.spines['top'].set_visible(False)
    ax.spines['right'].set_visible(False)
    fig.tight_layout()
    bar_chart_path = f'static/{safe_email}/student_{roll_no}_bar.png'
    plt.savefig(bar_chart_path, dpi=120)
    plt.close()

    # --- Chart 2: Trend line chart (only if multiple records) ---
    trend_chart_path = None
    if len(student_records) > 1:
        fig, ax = plt.subplots(figsize=(6, 4))
        totals = [r.get('total', 0) for r in student_records]
        entries = list(range(1, len(totals) + 1))
        ax.plot(entries, totals, marker='o', color='#000000', linewidth=2.5,
                markersize=7, markerfacecolor='#188ace', markeredgecolor='#000000', markeredgewidth=1.5)
        ax.fill_between(entries, totals, alpha=0.08, color='#188ace')
        ax.set_ylim(0, max(totals) * 1.2 if totals else 100)
        ax.set_xlabel('Entry #', fontsize=10)
        ax.set_ylabel('Total Marks', fontsize=10)
        ax.set_title(f'Performance Trend — {student_name}', fontsize=11, fontweight='bold')
        ax.set_xticks(entries)
        ax.spines['top'].set_visible(False)
        ax.spines['right'].set_visible(False)
        fig.tight_layout()
        trend_chart_path = f'static/{safe_email}/student_{roll_no}_trend.png'
        plt.savefig(trend_chart_path, dpi=120)
        plt.close()

    return render_template("student_detail.html",
                           student_name=student_name,
                           roll_no=roll_no,
                           records=student_records,
                           avg_per_subject=avg_per_subject,
                           best_record=best_record,
                           overall_avg=overall_avg,
                           record_count=len(student_records),
                           bar_chart_path=bar_chart_path,
                           trend_chart_path=trend_chart_path)

@app.route("/report-card/<roll_no>")
def report_card(roll_no):
    user_email = session.get('user_email')
    if not user_email:
        return redirect(url_for('login'))

    safe_email = user_email.replace('@', '_').replace('.', '_')
    user_folder = os.path.join('static', safe_email)
    marks_file = os.path.join(user_folder, "students_marks.json")

    if os.path.exists(marks_file):
        try:
            with open(marks_file, "r") as f:
                all_marks = json.load(f)
        except json.JSONDecodeError:
            all_marks = []
    else:
        all_marks = []

    if not isinstance(all_marks, list):
        all_marks = []

    student_records = [r for r in all_marks if str(r.get('roll_no', '')) == str(roll_no)]

    if not student_records:
        return redirect(url_for('all_students'))

    student_name = student_records[0].get('name', 'Unknown')
    
    subjects = ['math', 'english', 'chemistry', 'physics']
    subject_names = {
        'math': 'Mathematics',
        'english': 'English Literature',
        'chemistry': 'Chemistry',
        'physics': 'Physics'
    }
    
    subject_stats = {}
    for s in subjects:
        avg_score = round(sum(r.get(s, 0) for r in student_records) / len(student_records), 1)
        latest_score = student_records[-1].get(s, 0)
        max_score = max(r.get(s, 0) for r in student_records)
        
        if avg_score >= 90:
            grade = 'A+'
            status = 'Pass (Distinction)'
        elif avg_score >= 80:
            grade = 'A'
            status = 'Pass (First Class)'
        elif avg_score >= 70:
            grade = 'B'
            status = 'Pass (Second Class)'
        elif avg_score >= 60:
            grade = 'C'
            status = 'Pass'
        elif avg_score >= 35:
            grade = 'D'
            status = 'Pass'
        else:
            grade = 'F'
            status = 'Needs Improvement'

        subject_stats[s] = {
            'name': subject_names[s],
            'avg': avg_score,
            'latest': latest_score,
            'max': max_score,
            'grade': grade,
            'status': status
        }

    overall_avg = round(sum(r.get('avg', 0) for r in student_records) / len(student_records), 1)
    total_obtained = sum(s['avg'] for s in subject_stats.values())
    max_possible = 400

    if overall_avg >= 90:
        overall_grade = 'A+'
        remarks = 'Outstanding academic performance. Exemplary dedication across all subject areas.'
        standing = 'Distinction'
    elif overall_avg >= 80:
        overall_grade = 'A'
        remarks = 'Excellent academic standing. Consistently high standards maintained across assessments.'
        standing = 'First Division'
    elif overall_avg >= 70:
        overall_grade = 'B'
        remarks = 'Good progress demonstrated. Solid performance with potential for top-tier achievements.'
        standing = 'Second Division'
    elif overall_avg >= 60:
        overall_grade = 'C'
        remarks = 'Satisfactory performance. Regular review recommended in weaker subjects.'
        standing = 'Pass'
    else:
        overall_grade = 'F'
        remarks = 'Requires immediate academic intervention and structured counseling.'
        standing = 'Needs Improvement'

    from datetime import datetime
    current_date = datetime.now().strftime("%B %d, %Y")

    return render_template("report_card.html",
                           student_name=student_name,
                           roll_no=roll_no,
                           records=student_records,
                           record_count=len(student_records),
                           subject_stats=subject_stats,
                           overall_avg=overall_avg,
                           total_obtained=round(total_obtained, 1),
                           max_possible=max_possible,
                           overall_grade=overall_grade,
                           remarks=remarks,
                           standing=standing,
                           issue_date=current_date,
                           user_email=user_email)

@app.route("/all-students")
def all_students():
    user_email = session.get('user_email')
    if not user_email:
        return redirect(url_for('login'))

    safe_email = user_email.replace('@', '_').replace('.', '_')
    user_folder = os.path.join('static', safe_email)
    marks_file = os.path.join(user_folder, "students_marks.json")

    if os.path.exists(marks_file):
        try:
            with open(marks_file, "r") as f:
                all_marks = json.load(f)
        except json.JSONDecodeError:
            all_marks = []
    else:
        all_marks = []

    if not isinstance(all_marks, list):
        all_marks = []

    students_dict = {}
    for r in all_marks:
        roll = str(r.get('roll_no', 'N/A'))
        if roll not in students_dict:
            students_dict[roll] = {
                'name': r.get('name', 'Unknown'),
                'roll_no': roll,
                'records': []
            }
        students_dict[roll]['records'].append(r)

    student_list = []
    for roll, data in students_dict.items():
        recs = data['records']
        avg_score = round(sum(item.get('avg', 0) for item in recs) / len(recs), 1)
        best_total = max(item.get('total', 0) for item in recs)
        student_list.append({
            'name': data['name'],
            'roll_no': roll,
            'entry_count': len(recs),
            'overall_avg': avg_score,
            'best_total': best_total,
            'latest_math': recs[-1].get('math', 0),
            'latest_english': recs[-1].get('english', 0),
            'latest_chemistry': recs[-1].get('chemistry', 0),
            'latest_physics': recs[-1].get('physics', 0),
        })

    def get_roll_key(s):
        try:
            return (0, int(s['roll_no']))
        except (ValueError, TypeError):
            return (1, str(s['roll_no']))

    student_list.sort(key=get_roll_key)

    return render_template("all_students.html", students=student_list, total_count=len(student_list))

@app.route("/delete-student/<roll_no>", methods=['POST', 'GET'])
def delete_student(roll_no):
    user_email = session.get('user_email')
    if not user_email:
        return redirect(url_for('login'))

    safe_email = user_email.replace('@', '_').replace('.', '_')
    user_folder = os.path.join('static', safe_email)
    marks_file = os.path.join(user_folder, "students_marks.json")

    if os.path.exists(marks_file):
        try:
            with open(marks_file, "r") as f:
                all_marks = json.load(f)
        except json.JSONDecodeError:
            all_marks = []
    else:
        all_marks = []

    all_marks = [r for r in all_marks if str(r.get('roll_no', '')) != str(roll_no)]

    with open(marks_file, "w") as f:
        json.dump(all_marks, f, indent=4)

@app.route("/edit-entry/<roll_no>/<int:entry_idx>", methods=['GET', 'POST'])
def edit_entry(roll_no, entry_idx):
    user_email = session.get('user_email')
    if not user_email:
        return redirect(url_for('login'))

    safe_email = user_email.replace('@', '_').replace('.', '_')
    user_folder = os.path.join('static', safe_email)
    marks_file = os.path.join(user_folder, "students_marks.json")

    if os.path.exists(marks_file):
        try:
            with open(marks_file, "r") as f:
                all_marks = json.load(f)
        except json.JSONDecodeError:
            all_marks = []
    else:
        all_marks = []

    if not isinstance(all_marks, list):
        all_marks = []

    matching_indices = [i for i, r in enumerate(all_marks) if str(r.get('roll_no', '')) == str(roll_no)]
    if entry_idx < 0 or entry_idx >= len(matching_indices):
        return redirect(url_for('student_detail', roll_no=roll_no))

    global_idx = matching_indices[entry_idx]
    target_record = all_marks[global_idx]

    if request.method == 'POST':
        student_name = request.form.get('student_name', target_record.get('name', '')).strip().capitalize()
        math = float(request.form.get('math', 0))
        english = float(request.form.get('english', 0))
        chemistry = float(request.form.get('chemistry', 0))
        physics = float(request.form.get('physics', 0))

        total_marks = math + english + chemistry + physics
        avg = total_marks / 4.0

        all_marks[global_idx] = {
            "name": student_name,
            "roll_no": str(roll_no),
            "math": math,
            "english": english,
            "chemistry": chemistry,
            "physics": physics,
            "total": total_marks,
            "avg": round(avg, 1)
        }

        for r in all_marks:
            if str(r.get('roll_no', '')) == str(roll_no):
                r['name'] = student_name

        with open(marks_file, "w") as f:
            json.dump(all_marks, f, indent=4)

        return redirect(url_for('student_detail', roll_no=roll_no))

    return render_template("edit_entry.html",
                           record=target_record,
                           roll_no=roll_no,
                           entry_idx=entry_idx,
                           entry_num=entry_idx + 1)

@app.route("/delete-entry/<roll_no>/<int:entry_idx>", methods=['POST', 'GET'])
def delete_entry(roll_no, entry_idx):
    user_email = session.get('user_email')
    if not user_email:
        return redirect(url_for('login'))

    safe_email = user_email.replace('@', '_').replace('.', '_')
    user_folder = os.path.join('static', safe_email)
    marks_file = os.path.join(user_folder, "students_marks.json")

    if os.path.exists(marks_file):
        try:
            with open(marks_file, "r") as f:
                all_marks = json.load(f)
        except json.JSONDecodeError:
            all_marks = []
    else:
        all_marks = []

    matching_indices = [i for i, r in enumerate(all_marks) if str(r.get('roll_no', '')) == str(roll_no)]
    if 0 <= entry_idx < len(matching_indices):
        global_idx_to_remove = matching_indices[entry_idx]
        all_marks.pop(global_idx_to_remove)
        with open(marks_file, "w") as f:
            json.dump(all_marks, f, indent=4)

    has_remaining = any(str(r.get('roll_no', '')) == str(roll_no) for r in all_marks)
    if has_remaining:
        return redirect(url_for('student_detail', roll_no=roll_no))
    else:
        return redirect(url_for('analysismarks'))

@app.route("/delete-all-records", methods=['POST', 'GET'])
def delete_all_records():
    user_email = session.get('user_email')
    if not user_email:
        return redirect(url_for('login'))

    safe_email = user_email.replace('@', '_').replace('.', '_')
    user_folder = os.path.join('static', safe_email)
    marks_file = os.path.join(user_folder, "students_marks.json")

    with open(marks_file, "w") as f:
        json.dump([], f, indent=4)

    return redirect(url_for('analysismarks'))

@app.route("/logout")
def logout():
    session.pop('user_email', None)
    return redirect(url_for('login'))

if __name__ == '__main__':
    app.run(debug=True)

