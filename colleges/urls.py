from django.urls import path

from django.contrib.auth import views as auth_views

from colleges import views_portal, views_staff

urlpatterns = [
    # sign-in for everyone; students sign up with their email
    path("login/", auth_views.LoginView.as_view(template_name="colleges/portal/login.html", redirect_authenticated_user=True), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("register/", views_portal.register, name="register"),
    path("demo/", views_portal.demo, name="demo"),
    path("demo/reset/", views_portal.demo_reset, name="demo_reset"),
    path("demo/switch/", views_portal.demo_switch, name="demo_switch"),
    path("register/<str:token>/", views_portal.register_confirm, name="register_confirm"),
    # student portal
    path("portal/", views_portal.portal, name="portal"),
    path("portal/demo-profile/", views_portal.portal_demo_profile, name="portal_demo_profile"),
    path("portal/colleges/", views_portal.portal_colleges, name="portal_colleges"),
    path("portal/colleges/state/", views_portal.portal_colleges_state, name="portal_colleges_state"),
    path("portal/colleges/retry/", views_portal.portal_retry, name="portal_retry"),
    path("portal/list/", views_portal.portal_list_change, name="portal_list_change"),
    path("portal/lock/", views_portal.portal_lock, name="portal_lock"),
    path("portal/transcript/autofill/", views_portal.portal_transcript_autofill, name="portal_transcript_autofill"),
    path("portal/files/<int:pk>/", views_portal.portal_file, name="portal_file"),
    path("portal/files/<int:pk>/delete/", views_portal.portal_file_delete, name="portal_file_delete"),
    # staff
    path("", views_staff.dashboard, name="dashboard"),
    path("cell/<int:unitid>/<slug:key>/", views_staff.cell_edit, name="cell_edit"),
    path("column/<slug:key>/", views_staff.column_edit, name="column_edit"),
    path("columns/order/", views_staff.column_order, name="column_order"),
    path("college/<int:unitid>/", views_staff.college_detail, name="college_detail"),
    path("ugs-results/", views_staff.ugs_results, name="ugs_results"),
    path("programs/", views_staff.programs_grid, name="programs"),
    path("programs/list/", views_staff.programs_page, name="programs_list"),
    path("match/majors/", views_staff.majors_graph, name="majors_graph"),
    path("students/", views_staff.students_page, name="students"),
    path("students/add/", views_staff.student_name_edit, name="student_add"),
    path("students/hide-beta/", views_staff.students_hide_beta, name="students_hide_beta"),
    path("students/<str:code>/", views_staff.student_detail, name="student_detail"),
    path("students/<str:code>/delete/", views_staff.student_delete, name="student_delete"),
    path("students/<str:code>/name/", views_staff.student_name_edit, name="student_name_edit"),
    path("students/<str:code>/cell/<slug:key>/", views_staff.student_cell_edit, name="student_cell_edit"),
    path("students/<str:code>/file/<int:pk>/", views_staff.student_file, name="student_file"),
    path("match/", views_staff.match_page, name="match"),
    path("match/<str:code>/run/", views_staff.match_rerun, name="match_rerun"),
]
