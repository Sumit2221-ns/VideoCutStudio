[tool.vercel]
entrypoint = "my_package.api:app"
import streamlit as st
import ffmpeg
import plotly.graph_objects as go
import subprocess
import tempfile
import os
import uuid
from pathlib import Path
from copy import deepcopy


# ==========================================
# 1. PAGE CONFIGURATION
# ==========================================

st.set_page_config(
    page_title="VideoCut Studio",
    page_icon="🎬",
    layout="wide"
)


# ==========================================
# 2. CUSTOM CSS
# ==========================================

st.markdown("""
<style>
.main-title {
    font-size: 34px;
    font-weight: 700;
    color: #2563EB;
}
.subtitle {
    color: #888888;
    font-size: 15px;
}
.section-title {
    font-size: 20px;
    font-weight: 600;
    margin-top: 15px;
}
</style>
""", unsafe_allow_html=True)


# ==========================================
# 3. SESSION STATE
# ==========================================

defaults = {
    "cuts": [],
    "undo_stack": [],
    "redo_stack": [],
    "editor_version": 0,
    "workdir": tempfile.mkdtemp(prefix="videocut_"),
    "video_key": None,
    "input_path": None,
    "output_path": None
}

for key, value in defaults.items():
    if key not in st.session_state:
        st.session_state[key] = value


# ==========================================
# 4. CUT HISTORY FUNCTIONS
# ==========================================

def save_history():

    st.session_state.undo_stack.append(
        deepcopy(st.session_state.cuts)
    )

    # Keep last 50 editing actions
    if len(st.session_state.undo_stack) > 50:
        st.session_state.undo_stack.pop(0)

    st.session_state.redo_stack = []

    st.session_state.editor_version += 1
    st.session_state.output_path = None


def undo_cut():

    if not st.session_state.undo_stack:
        return

    st.session_state.redo_stack.append(
        deepcopy(st.session_state.cuts)
    )

    st.session_state.cuts = (
        st.session_state.undo_stack.pop()
    )

    st.session_state.editor_version += 1
    st.session_state.output_path = None


def redo_cut():

    if not st.session_state.redo_stack:
        return

    st.session_state.undo_stack.append(
        deepcopy(st.session_state.cuts)
    )

    st.session_state.cuts = (
        st.session_state.redo_stack.pop()
    )

    st.session_state.editor_version += 1
    st.session_state.output_path = None


def reset_cut_history():

    st.session_state.undo_stack = []
    st.session_state.redo_stack = []
    st.session_state.editor_version += 1


# ==========================================
# 5. HELPER FUNCTIONS
# ==========================================

def time_to_seconds(time_string):

    parts = time_string.strip().split(":")

    if len(parts) != 3:
        raise ValueError("Use HH:MM:SS format.")

    h, m, s = map(int, parts)

    if h < 0 or not 0 <= m < 60 or not 0 <= s < 60:
        raise ValueError("Invalid time format.")

    return h * 3600 + m * 60 + s


def seconds_to_time(seconds):

    seconds = int(seconds)

    h = seconds // 3600
    m = (seconds % 3600) // 60
    s = seconds % 60

    return f"{h:02d}:{m:02d}:{s:02d}"


def get_video_info(video_path):

    probe = ffmpeg.probe(video_path)

    video_stream = next(
        (
            stream for stream in probe["streams"]
            if stream["codec_type"] == "video"
        ),
        None
    )

    if video_stream is None:
        raise ValueError("No video stream found.")

    audio_stream = next(
        (
            stream for stream in probe["streams"]
            if stream["codec_type"] == "audio"
        ),
        None
    )

    duration = float(probe["format"]["duration"])

    return {
        "duration": duration,
        "width": video_stream.get("width", 0),
        "height": video_stream.get("height", 0),
        "fps": video_stream.get("avg_frame_rate", "Unknown"),
        "has_audio": audio_stream is not None
    }


def merge_cuts(cuts):

    cuts = sorted(cuts, key=lambda x: x[0])

    merged = []

    for start, end in cuts:

        if merged and start <= merged[-1][1]:

            merged[-1][1] = max(
                merged[-1][1],
                end
            )

        else:
            merged.append([start, end])

    return merged


def get_keep_segments(total_duration, remove_cuts):

    keep_segments = []

    current_position = 0.0

    for start, end in remove_cuts:

        if start > current_position:

            keep_segments.append(
                (current_position, start)
            )

        current_position = end

    if current_position < total_duration:

        keep_segments.append(
            (current_position, total_duration)
        )

    return keep_segments


def calculate_cut_duration(cuts):

    return sum(
        end - start
        for start, end in cuts
    )


# ==========================================
# 6. VIDEO PROCESSING FUNCTION
# ==========================================

def process_video(
    input_path,
    output_path,
    keep_segments,
    preserve_audio,
    video_preset,
    video_quality,
    audio_bitrate,
    total_output_duration,
    progress_bar
):

    if not keep_segments:
        raise ValueError("No video sections remain.")

    filter_parts = []
    concat_inputs = []

    for index, (start, end) in enumerate(keep_segments):

        filter_parts.append(
            f"[0:v:0]trim=start={start}:end={end},"
            f"setpts=PTS-STARTPTS[v{index}]"
        )

        concat_inputs.append(f"[v{index}]")

        if preserve_audio:

            filter_parts.append(
                f"[0:a:0]atrim=start={start}:end={end},"
                f"asetpts=PTS-STARTPTS[a{index}]"
            )

            concat_inputs.append(f"[a{index}]")

    if preserve_audio:

        filter_parts.append(
            "".join(concat_inputs) +
            f"concat=n={len(keep_segments)}:v=1:a=1"
            "[outv][outa]"
        )

    else:

        filter_parts.append(
            "".join(concat_inputs) +
            f"concat=n={len(keep_segments)}:v=1:a=0"
            "[outv]"
        )

    filter_complex = ";".join(filter_parts)

    command = [
        "ffmpeg",
        "-y",
        "-i", input_path,
        "-filter_complex", filter_complex,
        "-map", "[outv]",
        "-c:v", "libx264",
        "-preset", video_preset,
        "-crf", str(video_quality),
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart"
    ]

    if preserve_audio:

        command += [
            "-map", "[outa]",
            "-c:a", "aac",
            "-b:a", audio_bitrate
        ]

    command += [
        "-progress", "pipe:1",
        "-nostats",
        output_path
    ]

    log_path = output_path + ".log"

    with open(log_path, "w", encoding="utf-8") as log_file:

        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=log_file,
            text=True,
            bufsize=1
        )

        last_percent = 0

        for line in process.stdout:

            line = line.strip()

            if line.startswith("out_time_ms="):

                try:

                    elapsed = int(
                        line.split("=")[1]
                    ) / 1_000_000

                    percent = int(
                        min(
                            100,
                            (elapsed / total_output_duration) * 100
                        )
                    )

                    if percent >= last_percent:

                        progress_bar.progress(
                            percent,
                            text=f"Processing video: {percent}%"
                        )

                        last_percent = percent

                except (ValueError, ZeroDivisionError):
                    pass

        return_code = process.wait()

    if return_code != 0:

        with open(
            log_path,
            "r",
            encoding="utf-8",
            errors="replace"
        ) as file:

            error_text = file.read()[-5000:]

        raise RuntimeError(
            "FFmpeg processing failed:\n" + error_text
        )

    progress_bar.progress(
        100,
        text="Video processing completed!"
    )


# ==========================================
# 7. APPLICATION HEADER
# ==========================================

st.markdown(
    '<div class="main-title">🎬 VideoCut Studio</div>',
    unsafe_allow_html=True
)

st.markdown(
    '<div class="subtitle">'
    'Upload, preview, manage multiple cuts and export your video.'
    '</div>',
    unsafe_allow_html=True
)

st.divider()


# ==========================================
# 8. VIDEO UPLOAD
# ==========================================

st.markdown("### 📁 Upload Your Video")

uploaded_file = st.file_uploader(
    "Upload your video",
    type=["mp4", "mov", "mkv", "avi", "webm"],
    max_upload_size=1024
)

if uploaded_file is None:

    st.info("Upload a video to start editing.")
    st.stop()


video_key = (
    uploaded_file.name,
    uploaded_file.size
)

if st.session_state.video_key != video_key:

    extension = Path(uploaded_file.name).suffix

    input_path = os.path.join(
        st.session_state.workdir,
        "input" + extension
    )

    with open(input_path, "wb") as file:
        file.write(uploaded_file.getbuffer())

    st.session_state.input_path = input_path
    st.session_state.video_key = video_key

    st.session_state.cuts = []
    st.session_state.output_path = None

    reset_cut_history()


input_path = st.session_state.input_path


# ==========================================
# 9. VIDEO INFORMATION
# ==========================================

try:

    video_info = get_video_info(input_path)

except Exception as error:

    st.error(f"Unable to read video: {error}")
    st.stop()


duration = video_info["duration"]

video_size = uploaded_file.size / (1024 * 1024)

st.markdown("### 📊 Video Information")

col1, col2, col3, col4 = st.columns(4)

col1.metric(
    "Duration",
    seconds_to_time(duration)
)

col2.metric(
    "File Size",
    f"{video_size:.2f} MB"
)

col3.metric(
    "Resolution",
    f"{video_info['width']} × {video_info['height']}"
)

col4.metric(
    "Audio",
    "Available" if video_info["has_audio"] else "Not available"
)

st.divider()


# ==========================================
# 10. VIDEO PREVIEW
# ==========================================

st.markdown("### ▶️ Video Preview")

st.video(input_path)

st.divider()


# ==========================================
# 11. MULTIPLE CUT MANAGEMENT
# ==========================================

st.markdown("### ✂️ Multiple Cut Editor")

st.caption(
    "Add, edit, delete and manage multiple unwanted video sections."
)


# UNDO / REDO CONTROLS

col1, col2, col3, col4 = st.columns(4)

with col1:

    if st.button(
        "↶ Undo",
        disabled=not st.session_state.undo_stack,
        use_container_width=True
    ):

        undo_cut()
        st.rerun()


with col2:

    if st.button(
        "↷ Redo",
        disabled=not st.session_state.redo_stack,
        use_container_width=True
    ):

        redo_cut()
        st.rerun()


with col3:

    if st.button(
        "➕ Add Cut",
        type="primary",
        use_container_width=True
    ):

        save_history()

        st.session_state.cuts.append({
            "id": str(uuid.uuid4())[:8],
            "start": "00:00:00",
            "end": "00:00:10"
        })

        st.rerun()


with col4:

    if st.button(
        "🗑️ Clear All",
        disabled=not st.session_state.cuts,
        use_container_width=True
    ):

        save_history()
        st.session_state.cuts = []

        st.rerun()


st.caption(
    f"Total cut sections: {len(st.session_state.cuts)}"
)


# EDIT EXISTING CUTS

cut_intervals = []
valid_cuts = True

for index, cut in enumerate(st.session_state.cuts):

    cut_id = cut["id"]
    version = st.session_state.editor_version

    with st.form(
        key=f"cut_form_{cut_id}_{version}"
    ):

        st.markdown(
            f"**✂️ Cut Section {index + 1}**"
        )

        col1, col2 = st.columns(2)

        with col1:

            start_text = st.text_input(
                "Start time (HH:MM:SS)",
                value=cut["start"],
                key=f"start_{cut_id}_{version}"
            )

        with col2:

            end_text = st.text_input(
                "End time (HH:MM:SS)",
                value=cut["end"],
                key=f"end_{cut_id}_{version}"
            )

        col1, col2 = st.columns(2)

        with col1:

            update_clicked = st.form_submit_button(
                "💾 Apply Changes",
                use_container_width=True
            )

        with col2:

            delete_clicked = st.form_submit_button(
                "🗑️ Delete Section",
                use_container_width=True
            )

        if update_clicked:

            try:

                new_start = time_to_seconds(start_text)
                new_end = time_to_seconds(end_text)

                if new_start < 0 or new_end <= new_start:
                    raise ValueError(
                        "End time must be greater than start time."
                    )

                if new_end > duration:
                    raise ValueError(
                        "Selected time exceeds video duration."
                    )

                if (
                    start_text != cut["start"]
                    or end_text != cut["end"]
                ):

                    save_history()

                    cut["start"] = start_text
                    cut["end"] = end_text

                st.success("Cut section updated.")
                st.rerun()

            except ValueError as error:

                st.error(str(error))

        if delete_clicked:

            save_history()

            st.session_state.cuts = [
                item for item in st.session_state.cuts
                if item["id"] != cut_id
            ]

            st.rerun()


    # Read committed cut values

    try:

        start = time_to_seconds(cut["start"])
        end = time_to_seconds(cut["end"])

        if start < 0 or end <= start or end > duration:

            raise ValueError("Invalid cut time.")

        cut_intervals.append((start, end))

        st.caption(
            f"Selected: {seconds_to_time(start)} → "
            f"{seconds_to_time(end)} | "
            f"Duration: {seconds_to_time(end - start)}"
        )

    except ValueError as error:

        st.error(
            f"Cut Section {index + 1}: {error}"
        )

        valid_cuts = False

    st.divider()


if not st.session_state.cuts:

    st.info(
        "No cut sections added yet. Click Add Cut to begin."
    )


# ==========================================
# 12. VALIDATE AND MERGE CUTS
# ==========================================

if valid_cuts:

    merged_cuts = merge_cuts(cut_intervals)

else:

    merged_cuts = []


# ==========================================
# 13. VISUAL TIMELINE
# ==========================================

st.markdown("### 📽️ Visual Cutting Timeline")

if not cut_intervals:

    st.info(
        "Add a cut section to display the cutting timeline."
    )

elif valid_cuts:

    fig = go.Figure()

    # Green background = kept video

    fig.add_shape(
        type="rect",
        x0=0,
        x1=duration,
        y0=0,
        y1=1,
        fillcolor="#16A34A",
        opacity=0.75,
        line_width=0
    )

    # Red background = removed video

    for start, end in merged_cuts:

        fig.add_shape(
            type="rect",
            x0=start,
            x1=end,
            y0=0,
            y1=1,
            fillcolor="#EF4444",
            opacity=0.95,
            line_width=0
        )

        fig.add_annotation(
            x=(start + end) / 2,
            y=0.5,
            text=f"{seconds_to_time(start)} - "
                 f"{seconds_to_time(end)}",
            showarrow=False,
            font=dict(color="white", size=10)
        )

    fig.update_layout(
        height=160,
        margin=dict(l=10, r=10, t=15, b=40),
        xaxis=dict(
            range=[0, duration],
            title="Video Timeline (seconds)",
            showgrid=True
        ),
        yaxis=dict(
            visible=False,
            range=[0, 1]
        ),
        showlegend=False
    )

    st.plotly_chart(
        fig,
        use_container_width=True,
        key="cut_timeline"
    )

    st.markdown(
        "🟩 Green = Keep video &nbsp;&nbsp;&nbsp; "
        "🟥 Red = Remove video",
        unsafe_allow_html=True
    )


# ==========================================
# 14. DURATION CALCULATION
# ==========================================

if valid_cuts:

    removed_duration = calculate_cut_duration(
        merged_cuts
    )

else:

    removed_duration = 0


remaining_duration = duration - removed_duration

st.markdown("### 📊 Editing Summary")

col1, col2, col3 = st.columns(3)

col1.metric(
    "Original Duration",
    seconds_to_time(duration)
)

col2.metric(
    "Removed Duration",
    seconds_to_time(removed_duration)
)

col3.metric(
    "Final Duration",
    seconds_to_time(remaining_duration)
)


if len(merged_cuts) < len(cut_intervals):

    st.info(
        "Some cut sections overlap or touch each other. "
        "They will be treated as one continuous removal section."
    )


# ==========================================
# 15. EXPORT SETTINGS
# ==========================================

st.divider()

st.markdown("### ⚙️ Export Settings")

col1, col2 = st.columns(2)

with col1:

    st.markdown("**Video Settings**")

    video_preset = st.selectbox(
        "Encoding Speed",
        [
            "ultrafast",
            "veryfast",
            "fast",
            "medium",
            "slow"
        ],
        index=3
    )

    video_quality = st.slider(
        "Video Quality (CRF)",
        min_value=18,
        max_value=28,
        value=23,
        help="Lower CRF means higher quality and usually larger files."
    )


with col2:

    st.markdown("**Audio Settings**")

    preserve_audio = st.checkbox(
        "Preserve original audio",
        value=video_info["has_audio"],
        disabled=not video_info["has_audio"]
    )

    audio_bitrate = st.selectbox(
        "Audio Bitrate",
        ["128k", "192k", "256k", "320k"],
        index=0
    )


output_name = st.text_input(
    "Output filename",
    value="edited_video.mp4"
)


# ==========================================
# 16. EXPORT VIDEO
# ==========================================

st.divider()

st.markdown("### 🚀 Export Video")

if st.button(
    "✂️ Remove Selected Sections",
    type="primary",
    use_container_width=True
):

    if not cut_intervals:

        st.error(
            "Please add at least one cut section."
        )

    elif not valid_cuts:

        st.error(
            "Please correct all invalid cut times."
        )

    elif remaining_duration <= 0.01:

        st.error(
            "You cannot remove the entire video."
        )

    elif not output_name.strip().lower().endswith(".mp4"):

        st.error(
            "Output filename must end with .mp4."
        )

    else:

        keep_segments = get_keep_segments(
            duration,
            merged_cuts
        )

        if not keep_segments:

            st.error("No video sections remain.")

        else:

            safe_name = Path(output_name.strip()).name

            output_path = os.path.join(
                st.session_state.workdir,
                safe_name
            )

            progress_bar = st.progress(
                0,
                text="Preparing video..."
            )

            try:

                process_video(
                    input_path=input_path,
                    output_path=output_path,
                    keep_segments=keep_segments,
                    preserve_audio=preserve_audio,
                    video_preset=video_preset,
                    video_quality=video_quality,
                    audio_bitrate=audio_bitrate,
                    total_output_duration=remaining_duration,
                    progress_bar=progress_bar
                )

                st.session_state.output_path = output_path

                st.success(
                    "Video edited successfully!"
                )

                st.rerun()

            except Exception as error:

                st.error(
                    f"Video processing failed: {error}"
                )


# ==========================================
# 17. DOWNLOAD FINAL VIDEO
# ==========================================

if (
    st.session_state.output_path
    and os.path.exists(st.session_state.output_path)
):

    st.divider()

    st.markdown("### 📥 Download Edited Video")

    output_path = st.session_state.output_path

    output_size = (
        os.path.getsize(output_path) / (1024 * 1024)
    )

    st.metric(
        "Output File Size",
        f"{output_size:.2f} MB"
    )

    with open(output_path, "rb") as file:

        video_bytes = file.read()

    st.download_button(
        label="⬇️ Download Edited Video",
        data=video_bytes,
        file_name=Path(output_path).name,
        mime="video/mp4",
        use_container_width=True
    )

    st.markdown("**Edited Video Preview**")

    st.video(output_path)

    st.success(
        "Your edited video is ready!"
    )


# ==========================================
# 18. FOOTER
# ==========================================

st.divider()

st.caption(
    "VideoCut Studio | Powered by Python, Streamlit and FFmpeg"
)
