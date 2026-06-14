from django.db import models
from django.utils import timezone

class Ministry(models.Model):
    name = models.CharField(max_length=100)
    rank = models.CharField(max_length=20, choices=[('cabinet', 'Cabinet Minister'), ('mos_ic', 'Minister of State (Independent Charge)'), ('mos', 'Minister of State')], default='0')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name   
    
class Region(models.Model):
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    status = models.BooleanField(default=True) 
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

class political_party(models.Model):
    name = models.CharField(max_length=100)
    abbreviation = models.CharField(max_length=100)
    founded_date = models.DateField()
    headquarters = models.CharField(max_length=200)
    party_icon = models.ImageField(upload_to='party_icons/', null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

class User(models.Model):
    username = models.CharField(max_length=150,null=True, blank=True)
    password = models.CharField(max_length=128)
    email = models.EmailField(null=True, blank=True)
    first_name = models.CharField(max_length=30,default='')
    last_name = models.CharField(max_length=30,default='')
    dob = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=20, blank=True, null=True, choices=[('Male','Male'),('Female','Female'),('Other','Other')])
    contact_no = models.CharField(max_length=15, blank=True, null=True)
    pa_contact_no = models.CharField(max_length=15, blank=True, null=True)
    designation = models.CharField(max_length=100, blank=True)
    profile_photo = models.ImageField(upload_to='profiles/', null=True, blank=True)
    cover_photo = models.ImageField(upload_to='cover_photo',null=True,blank=True)
    position = models.CharField(max_length=100, blank=True)
    marital_status = models.CharField(max_length=80,default='',choices=[('married','married'),('unmarried','unmarried')])
    role = models.CharField(max_length=50, choices=[('admin', 'Admin'), ('user', 'User'),('politician', 'Politician'),('politician_staff','Politician Staff'),('photographer','Photographer'),('media_personnel','Media Personnel')], default='user')
    region = models.ForeignKey(Region, on_delete=models.SET_NULL, null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    aadhaar = models.CharField(max_length=15, blank=True, null=True)
    address = models.TextField(blank=True, null=True)
    pin_code = models.CharField(max_length=6, blank=True, null=True)
    politician = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True)
    module_permissions = models.JSONField(default=list, blank=True)
    district = models.CharField(max_length=100, blank=True, null=True)
    state = models.CharField(max_length=100, blank=True, null=True)
    parliamentary_constituency = models.CharField(max_length=100, blank=True, null=True)
    assembly_constituency = models.CharField(max_length=100, blank=True, null=True)
    temp_parliamentary_constituency = models.CharField(max_length=100, blank=True, null=True)
    temp_assembly_constituency = models.CharField(max_length=100, blank=True, null=True)
    temp_address = models.TextField(blank=True, null=True)
    temp_district = models.CharField(max_length=100, blank=True, null=True)
    temp_state = models.CharField(max_length=100, blank=True, null=True)
    temp_pin_code = models.CharField(max_length=6, blank=True, null=True)
    education = models.CharField(max_length=50, blank=True, null=True)
    profession = models.JSONField(default=list, blank=True)   # stores list
    is_professional = models.BooleanField(default=False)
    professional_domain = models.CharField(max_length=100, blank=True)
    professional_designation = models.CharField(max_length=100, blank=True)
    lang_hindi = models.BooleanField(default=False)
    lang_english = models.BooleanField(default=False)
    lang_other = models.BooleanField(default=False)
    social_instagram = models.URLField(blank=True, null=True)
    social_x = models.URLField(blank=True, null=True)
    social_facebook = models.URLField(blank=True, null=True)
    social_linkedin = models.URLField(blank=True, null=True)
    party_name = models.CharField(max_length=100, blank=True)
    party_state = models.CharField(max_length=100, blank=True)
    party_designation = models.CharField(max_length=100, blank=True)
    ministry = models.ForeignKey('Ministry', on_delete=models.SET_NULL, null=True, blank=True)
    date_of_marriage = models.DateField(null=True, blank=True)
    spouse_name = models.CharField(max_length=100, blank=True)
    sons_count = models.IntegerField(default=0)
    daughters_count = models.IntegerField(default=0)
    father_name = models.CharField(max_length=100, blank=True)
    mother_name = models.CharField(max_length=100, blank=True)
    place_of_birth = models.CharField(max_length=100, blank=True)
    special_interests = models.TextField(blank=True)
    countries_visited = models.TextField(blank=True)
    hobbies = models.TextField(blank=True)
    sports_clubs = models.TextField(blank=True)
    # alternate_contact = models.CharField(max_length=15, blank=True, null=True)
    mobile_numbers_list = models.JSONField(default=list, blank=True)
    landline_numbers_list = models.JSONField(default=list, blank=True)
    pa_contact_numbers_list = models.JSONField(default=list, blank=True)
    email_addresses = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def get_full_name(self):
        full_name = f"{self.first_name} {self.last_name}".strip()
        return full_name if full_name else self.username

    @property
    def leader_type(self):
        if not self.designation:
            return ""
        des = self.designation.lower()
        if "lok sabha" in des:
            return "Lok Sabha Member"
        elif "rajya sabha" in des:
            return "Rajya Sabha Member"
        elif "mla" in des:
            return "MLA"
        elif "mlc" in des:
            return "MLC"
        return ""

    @property
    def ministry_display_name(self):
        if not self.ministry:
            return ""
        name = str(self.ministry.name).strip()
        if not name:
            return ""
        if name.lower().startswith("ministry of"):
            return name
        return f"Ministry of {name}"

    @property
    def minister_rank_display(self):
        if not self.ministry:
            return ""
        rank = self.ministry.rank
        if rank == 'cabinet':
            return "Cabinet Minister"
        if rank == 'mos_ic':
            return "Minister of State (IC)"
        if rank == 'mos':
            return "Minister of State"
        return "Minister"

    @property
    def office_display(self):
        if self.minister_rank_display and self.ministry_display_name:
            return f"{self.minister_rank_display} · {self.ministry_display_name}"
        if self.designation:
            return self.designation
        if self.party_designation:
            return self.party_designation
        return ""

    @property
    def position_location_display(self):
        parts = []
        if self.leader_type:
            parts.append(self.leader_type)
        if self.resolved_constituency:
            parts.append(self.resolved_constituency)
        if self.resolved_state:
            parts.append(self.resolved_state)
        if parts:
            return " · ".join(parts)
        if self.position:
            return self.position
        return ""

    @property
    def resolved_constituency(self):
        if self.district:
            return self.district
        if self.position:
            if "," in self.position:
                return self.position.split(',')[0].strip()
            elif self.position == "Nominated":
                return "Nominated"
        return ""

    @property
    def resolved_state(self):
        if self.state:
            return self.state
        if self.position:
            if "," in self.position:
                return self.position.split(',')[1].strip()
            elif self.position != "Nominated":
                return self.position.strip()
        return ""

    def __str__(self):
        return f"{self.first_name} {self.last_name} | {self.contact_no}"
    
class UserAddress(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    street = models.CharField(max_length=200)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=100)
    postal_code = models.CharField(max_length=20)
    country = models.CharField(max_length=100)
    temp_street = models.CharField(max_length=200, blank=True, null=True)
    temp_city = models.CharField(max_length=100, blank=True, null=True)
    temp_state = models.CharField(max_length=100, blank=True, null=True)
    temp_postal_code = models.CharField(max_length=20, blank=True, null=True)
    temp_country = models.CharField(max_length=100, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    ADDRESS_TYPE = (
        ('permanent', 'Permanent'),
        ('temporary', 'Temporary'),
    )

    user = models.ForeignKey(User, on_delete=models.CASCADE)
    address_type = models.CharField(max_length=20,choices=ADDRESS_TYPE)
    street = models.TextField(blank=True)
    city = models.CharField(max_length=100, blank=True)
    district = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    postal_code = models.CharField(max_length=10, blank=True)
    country = models.CharField(max_length=100, default="India")

    created_at = models.DateTimeField(auto_now_add=True)
class election_history(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)   
    political_party = models.ForeignKey(political_party,on_delete=models.CASCADE)
    election_year = models.CharField(max_length=20,default='')
    opponent = models.CharField(max_length=70,default='')
    remark = models.TextField(default='')
    created_at = models.DateTimeField(auto_now_add=True)

class Education_background(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)   
    name = models.CharField(max_length=100)
    passing_year = models.CharField(max_length=20)
    score = models.CharField(max_length=10)
    created_at = models.DateTimeField(auto_now_add=True)

class UserMinistryPortfolio(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)

    rank = models.CharField(max_length=50)

    ministry = models.ForeignKey(
        Ministry,
        on_delete=models.SET_NULL,
        null=True
    )

    created_at = models.DateTimeField(auto_now_add=True)

class UserMobile(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)

    mobile_number = models.CharField(max_length=15)

    is_primary = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)

class UserLandline(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    landline_number = models.CharField(max_length=20)
    created_at = models.DateTimeField(auto_now_add=True)   

class UserEmail(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='extra_emails')
    email = models.EmailField()
    is_primary = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.email} ({'primary' if self.is_primary else 'extra'})"

class UserPersonalSecretary(models.Model):
    user            = models.OneToOneField(User, on_delete=models.CASCADE, related_name='personal_secretary')
    name            = models.CharField(max_length=100, blank=True)
    mobile_number   = models.CharField(max_length=15, blank=True)
    landline_number = models.CharField(max_length=20, blank=True)
    email           = models.EmailField(blank=True, null=True)
    created_at      = models.DateTimeField(auto_now_add=True)
    updated_at      = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"PS of {self.user} — {self.name}"

class Category(models.Model):
    name = models.CharField(max_length=100)
    description = models.TextField()
    status = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name

class Schedule(models.Model):
    TASK_TYPE = [('task', 'Task'), ('event', 'Event')]
    STATUS = [('holiday', 'Holiday'), ('occupied', 'Occupied')]
    PRIORITY = [('medium', 'Medium'), ('high', 'High')]

    user = models.ForeignKey(User, on_delete=models.CASCADE)
    title = models.CharField(max_length=200)
    schedule_type = models.CharField(max_length=10, choices=TASK_TYPE)
    category = models.CharField(max_length=100)
    status = models.CharField(max_length=10, choices=STATUS)
    priority = models.CharField(max_length=10, choices=PRIORITY)
    date = models.DateField()
    location = models.CharField(max_length=255, blank=True)
    description = models.TextField(blank=True)
    start_datetime = models.DateTimeField()
    end_datetime = models.DateTimeField()

    def color(self):
        if self.status == 'holiday':
            return '#2ecc71'
        if self.priority == 'high':
            return '#e74c3c'
        return '#f1c40f'
    
class Wishgroup(models.Model):
    name = models.CharField(max_length=100)
    status = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name   

class Birthday(models.Model):
    user = models.ForeignKey(User,on_delete=models.CASCADE)
    wishgroup = models.ForeignKey(Wishgroup,on_delete=models.CASCADE)
    is_favorite = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

class BirthdaySchedule(models.Model):
    birthday = models.ForeignKey(Birthday, on_delete=models.CASCADE)
    sender = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='birthday_schedule_sender')
    message = models.TextField()
    schedule_date = models.DateField(default=timezone.localdate)
    scheduled_time = models.TimeField()
    is_sent = models.BooleanField(default=False)
    reply_message = models.TextField(blank=True)
    replied_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class WishTemplate(models.Model):
    name = models.CharField(max_length=120)
    message = models.TextField()
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class BirthdayWish(models.Model):
    birthday = models.ForeignKey(Birthday, on_delete=models.CASCADE, related_name='wishes')
    sender = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='birthday_wishes_sent')
    template = models.ForeignKey(WishTemplate, on_delete=models.SET_NULL, null=True, blank=True)
    message = models.TextField()
    reply_message = models.TextField(blank=True)
    scheduled_time = models.TimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    replied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']


class UserFollow(models.Model):
    follower = models.ForeignKey(User,on_delete=models.CASCADE,related_name='following')
    following = models.ForeignKey(User,on_delete=models.CASCADE,related_name='followers')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('follower', 'following')
        indexes = [
            models.Index(fields=['follower']),
            models.Index(fields=['following']),
        ]

    def __str__(self):
        return f"{self.follower} → {self.following}"

class Post(models.Model):
    POST_TYPE_CHOICES = [
        ('Public', 'Public'),
        ('Private', 'Private'),
    ]

    CONTENT_TYPE_CHOICES = [
        ('Text', 'Text'),
        ('Poll', 'Poll'),
        ('Image', 'Image'),
        ('Video', 'Video'),
    ]

    user = models.ForeignKey('User', on_delete=models.CASCADE)
    title = models.CharField(max_length=200)
    location = models.CharField(max_length=100, blank=True, null=True)
    post_type = models.CharField(max_length=10, choices=POST_TYPE_CHOICES, default='Public')
    content_type = models.CharField(max_length=10, choices=CONTENT_TYPE_CHOICES, default='Text')
    content_text = models.TextField(blank=True, null=True)
    content_file = models.FileField(upload_to='posts/', blank=True, null=True)
    sehmat_count = models.PositiveIntegerField(default=0)
    ashymat_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"{self.user.username} - {self.title}"

    @property
    def images_list(self):
        return [m for m in self.media_files.all() if m.media_type == 'Image']

    @property
    def videos_list(self):
        return [m for m in self.media_files.all() if m.media_type == 'Video']


class PostMedia(models.Model):
    MEDIA_TYPE_CHOICES = [
        ('Image', 'Image'),
        ('Video', 'Video'),
    ]

    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name='media_files')
    file = models.FileField(upload_to='posts/')
    media_type = models.CharField(max_length=10, choices=MEDIA_TYPE_CHOICES)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['id']

    def __str__(self):
        return f"{self.post_id} - {self.media_type}"
    
class PostReaction(models.Model):
    REACTION_CHOICES = [
        ('sehmat', 'Sehmat'),
        ('ashymat', 'Ashymat')
    ]
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    post = models.ForeignKey(Post, on_delete=models.CASCADE)
    reaction = models.CharField(max_length=10, choices=REACTION_CHOICES)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'post')

class Poll(models.Model):
    post = models.OneToOneField(Post, on_delete=models.CASCADE, related_name='poll')
    is_active = models.BooleanField(default=True)

    def total_votes(self):
        return sum(option.votes for option in self.options.all())
    
class PollOption(models.Model):
    poll = models.ForeignKey(Poll, on_delete=models.CASCADE, related_name='options')
    option_text = models.CharField(max_length=255)
    votes = models.PositiveIntegerField(default=0)

    @property
    def percentage(self):
        total = self.poll.total_votes()
        if total == 0:
            return 0
        return round((self.votes / total) * 100)

    def __str__(self):
        return self.option_text

    
class PollVote(models.Model):
    poll = models.ForeignKey(Poll, on_delete=models.CASCADE)
    option = models.ForeignKey(PollOption, on_delete=models.CASCADE)
    user = models.ForeignKey(User, on_delete=models.CASCADE)

    class Meta:
        unique_together = ('poll', 'user')
    
class Task(models.Model):
    TYPE_CHOICES = (
        ('agenda', 'Agenda'),
        ('complaint', 'Complaint'),
        ('development', 'Development'),
        ('suggestion', 'Suggestion'),
    )
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    start_date = models.DateField()
    delivery_date  = models.DateField(null=True, blank=True)
    priority = models.CharField(max_length=50,choices=[('low','low'),('medium','medium'),('high','high')],null=True, blank=True)
    title = models.CharField(max_length=200)
    description = models.TextField()
    progress = models.IntegerField(default=0)
    region = models.ForeignKey(Region,on_delete=models.CASCADE)
    officer_incharge = models.ForeignKey(User,on_delete=models.CASCADE,related_name='officer_incharge')
    document = models.FileField(upload_to='Task_documents/',null=True,blank=True)
    type = models.CharField(max_length=20, choices=TYPE_CHOICES)
    update_by = models.ForeignKey(User,on_delete=models.CASCADE,related_name='update_by',null=True, blank=True)
    is_reviewed = models.BooleanField(default=False)
    status = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user.username} - {self.title}"

class task_attachments(models.Model):
    task = models.ForeignKey(Task,on_delete=models.CASCADE, related_name="attachment_img")
    document = models.ImageField(upload_to="Task_attachment/", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
   

class ContactUs(models.Model):
    name = models.CharField(max_length=150)
    email = models.EmailField()
    phone = models.CharField(max_length=20, blank=True, null=True)
    subject = models.CharField(max_length=200)
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name} - {self.subject}"  

class SuggestionReply(models.Model):
    task = models.ForeignKey(Task,on_delete=models.CASCADE, related_name="replies")
    description = models.TextField()
    document = models.FileField(upload_to="Task_documents/", null=True, blank=True)
    progress = models.IntegerField(null=True, blank=True)
    update_by = models.ForeignKey(User,on_delete=models.CASCADE, related_name="reply_update_by")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Reply for {self.task.id}"   

class SuggestionReplyAttachment(models.Model):
    reply = models.ForeignKey(SuggestionReply, on_delete=models.CASCADE, related_name="attachments")
    document = models.ImageField(upload_to="Task_documents/replies/", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

# ----------------visitor managment system -----------------
class Appointment(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="appointments")
    politician = models.ForeignKey(User,on_delete=models.CASCADE,related_name="appointments_received",limit_choices_to={'role': 'politician'})
    visit_date = models.DateField(null=True,blank=True)
    requested_visit_date = models.DateField()
    requested_end_date = models.DateField(null=True,blank=True)
    visit_time = models.TimeField(null=True,blank=True)
    duration = models.IntegerField(default=0)
    total_persons = models.IntegerField(default=1)
    purpose = models.TextField(blank=True)
    status = models.CharField(max_length=20,choices=[('pending', 'Pending'),('approved', 'Approved'),('rejected', 'Rejected'),],default='pending')
    location = models.CharField(max_length=255, blank=True)
    requested_location = models.CharField(max_length=255, blank=True)
    connect_via = models.CharField(max_length=50, blank=True, null=True)
    reference = models.CharField(max_length=255, blank=True, null=True)
    priority = models.CharField(max_length=20, choices=[('low', 'Low'), ('medium', 'Medium'), ('high', 'High'), ('critical', 'Critical')], default='low')
    approved_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user} -> {self.politician} ({self.visit_date})"

    @property
    def is_past_meeting(self):
        from django.utils import timezone
        import datetime
        now = timezone.now()
        
        if not self.visit_date:
            return False
            
        if not self.visit_time:
            return self.visit_date <= now.date()
            
        # Combine date and time and make it aware
        meeting_datetime = timezone.make_aware(
            datetime.datetime.combine(self.visit_date, self.visit_time)
        )
        return meeting_datetime <= now

class AppointmentVisitor(models.Model):
    appointment = models.ForeignKey(Appointment, on_delete=models.CASCADE, related_name="visitors")
    name = models.CharField(max_length=100)
    designation = models.CharField(max_length=100, blank=True)
    mobile = models.CharField(max_length=15)
    aadhar_no = models.CharField(max_length=15)
    location = models.CharField(max_length=255, blank=True)
    is_allowed = models.BooleanField(default=True)

    def __str__(self):
        return self.name           

class PhotographerUpload(models.Model):
    photographer = models.ForeignKey(User, on_delete=models.CASCADE)
    mobile = models.CharField(max_length=15)
    image = models.ImageField(upload_to="photographer_uploads/")
    note = models.CharField(max_length=255, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-id']


class Notification(models.Model):
    MODULE_CHOICES = (
        ('general', 'General'),
        ('appointment', 'Appointment'),
        ('agenda', 'Agenda'),
        ('complaint', 'Complaint'),
        ('suggestion', 'Suggestion'),
        ('birthday', 'Birthday'),
    )

    sender = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='notifications_sent'
    )
    recipient = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='notifications_received'
    )
    module = models.CharField(max_length=20, choices=MODULE_CHOICES, default='general')
    title = models.CharField(max_length=200)
    message = models.TextField()
    action_url = models.CharField(max_length=255, blank=True)
    reference_type = models.CharField(max_length=50, blank=True)
    reference_id = models.PositiveIntegerField(null=True, blank=True)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.recipient.username} - {self.title}"
  

class State(models.Model):
    name = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']
        
    def __str__(self):
        return self.name

class District(models.Model):
    name = models.CharField(max_length=100)
    state = models.ForeignKey(State, on_delete=models.CASCADE, related_name='districts')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name} ({self.state.name})" 
    
class Constituency(models.Model):
    name = models.CharField(max_length=100)
    state = models.ForeignKey(State, on_delete=models.CASCADE, related_name='constituencies')
    type = models.CharField(max_length=50, choices=[('LS', 'Lok Sabha'), ('RS', 'Rajya Sabha'),('MLA', 'MLA'),('MLC','MLC')],null=True,blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

class PositionHeld(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='positions_held')
    tenure = models.DateField(null=True, blank=True)
    position_to = models.DateField(null=True, blank=True)
    position = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user.username} - {self.position}"

class Invitation(models.Model):
    sender = models.ForeignKey(User, on_delete=models.CASCADE, related_name='invitations_sent')
    politician = models.ForeignKey(User, on_delete=models.CASCADE, related_name='invitations_received', limit_choices_to={'role': 'politician'})
    location = models.CharField(max_length=255, blank=True)
    date = models.DateField()
    time = models.TimeField()
    message = models.TextField(blank=True)
    approval_status = models.CharField(max_length=20, choices=[('pending', 'Pending'), ('approved', 'Approved'), ('rejected', 'Rejected')], default='pending')
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Invitation from {self.sender.username} to {self.politician.username}"

    @property
    def invitation_type(self):
        if self.message and self.message.startswith("Type: "):
            parts = self.message.replace("\r\n", "\n").split("\n", 1)
            return parts[0].replace("Type: ", "").strip()
        return "General"

    @property
    def raw_message(self):
        if self.message and self.message.startswith("Type: "):
            parts = self.message.replace("\r\n", "\n").split("\n\n", 1)
            if len(parts) > 1:
                return parts[1]
            return ""
        return self.message


class Invitationattachment(models.Model):
    invitation = models.ForeignKey(Invitation, on_delete=models.CASCADE, related_name='attachments')
    document = models.FileField(upload_to="invitations/attachments/")
    created_at = models.DateTimeField(auto_now_add=True)



