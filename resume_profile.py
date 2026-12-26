"""Extract a reviewable, private job-matching profile from a local resume.

The generated file contains role preferences and recognized skill keywords,
not the resume text or personal contact details. Nothing is uploaded.
"""
import argparse
import json
import re
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree
import monitor

MAX_RESUME_SIZE = 20 * 1024 * 1024
ADDITIONAL_SKILLS = (
    'Spring Framework','Spring Security','Spring MVC','Spring Data JPA','JPA',
    'Maven','Gradle','Git','GitHub Actions','GitLab CI','Azure DevOps',
    'RabbitMQ','ActiveMQ','Apache Spark','Apache Flink','Apache Camel',
    'Oracle','MySQL','MongoDB','Cassandra','DynamoDB','SQL Server',
    'TypeScript','JavaScript','Node.js','Python','Go','Golang','C#','.NET',
    'C++','React','Angular','Vue.js','GraphQL','gRPC','OpenAPI',
    'AWS','Azure','GCP','Terraform','Helm','Prometheus','Dynatrace',
    'Datadog','Splunk','Kibana','Apigee','OAuth 2.0','JWT','mTLS',
    'JUnit 5','WireMock','Testcontainers','Selenium','Playwright',
    'Linux','Bash','DevOps','CI/CD','Kubernetes','Docker',
    'Machine Learning','Data Engineering','ETL','Snowflake','Databricks',
)


def resume_text(path):
    path = Path(path)
    if not path.is_file() or path.stat().st_size > MAX_RESUME_SIZE:
        raise ValueError('Choose an existing resume file smaller than 20 MB')
    suffix = path.suffix.lower()
    if suffix == '.txt':
        text = path.read_text(encoding='utf-8-sig')
    elif suffix == '.docx':
        with zipfile.ZipFile(path) as archive:
            item = archive.getinfo('word/document.xml')
            if item.file_size > MAX_RESUME_SIZE:
                raise ValueError('DOCX content is too large')
            root = ElementTree.fromstring(archive.read(item))
            namespace = {'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
            paragraphs = []
            for paragraph in root.findall('.//w:p',namespace):
                paragraphs.append(''.join(node.text or '' for node in paragraph.findall('.//w:t',namespace)))
            text = '\n'.join(paragraphs)
    elif suffix == '.pdf':
        try:
            from pypdf import PdfReader
        except ImportError:
            raise ValueError('Install requirements-resume.txt for PDF extraction') from None
        reader = PdfReader(path)
        if reader.is_encrypted:
            raise ValueError('Use an unencrypted copy of your resume')
        if len(reader.pages) > 50:
            raise ValueError('Resume PDF must have 50 pages or fewer')
        text = '\n'.join(page.extract_text() or '' for page in reader.pages)
    else:
        raise ValueError('Use a text PDF, DOCX or UTF-8 TXT resume')
    if not text.strip():
        raise ValueError('No readable resume text; use a text-based PDF, DOCX or TXT')
    return text


def derive_profile(text, default, roles=None, additional_skills=None):
    normalized = ' '.join(text.split())
    # A dictionary match is a starting point, not evidence of proficiency.
    candidates = list(dict.fromkeys([*default['skills'],*ADDITIONAL_SKILLS]))
    found = [skill for skill in candidates if monitor.keywords(normalized,skill)]
    found.extend(additional_skills or [])
    # If no skills detected, never silently substitute unrelated defaults.
    found = list(dict.fromkeys(found))
    if not found:
        raise ValueError('No recognized skills found; add accurate skills with --skill or edit a profile manually')
    profile = {
        'roles':roles or default['roles'],
        'skills':found,
        'minimum_skill_matches':min(default['minimum_skill_matches'],len(found)),
        'countries':default['countries']
    }
    return monitor.validate_matching_profile(profile)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('resume',type=Path)
    parser.add_argument('--output',type=Path,default=monitor.MATCH_PROFILE)
    parser.add_argument('--role',action='append',help='Desired job title; repeat for multiple roles')
    parser.add_argument('--skill',action='append',help='Add a verified skill; repeat for multiple skills')
    args = parser.parse_args()
    profile = derive_profile(resume_text(args.resume),monitor.read_json(monitor.CONFIG)['profile'],args.role,args.skill)
    if args.output.exists():
        parser.error('Output already exists; review or rename the old private profile before replacing it')
    with args.output.open('x',encoding='utf-8') as out:
        json.dump(profile,out,ensure_ascii=False,indent=2)
        out.write('\n')
    print(f'Private matching profile created: {len(profile["skills"])} skills, {len(profile["roles"])} target roles.')
    print('Review skills and target roles before use. No resume text or contact information was printed or uploaded.')
    return 0

if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, OSError, KeyError, zipfile.BadZipFile, ElementTree.ParseError):
        # Don't dump private file contents or exception details from document parsers.
        print('Profile generation stopped. Check the resume format, extracted text, dependencies and accurate skill preferences.',file=sys.stderr)
        raise SystemExit(1)
