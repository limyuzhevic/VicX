// VicX media probe (C++): parses MP4 boxes, prints JSON {duration_sec,width,height,bytes}.
// Genuinely used by the Python worker to verify each finished preview video.
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>
static uint32_t be32(const unsigned char* p){return (uint32_t(p[0])<<24)|(uint32_t(p[1])<<16)|(uint32_t(p[2])<<8)|p[3];}
static uint64_t be64(const unsigned char* p){return (uint64_t(be32(p))<<32)|be32(p+4);}
int main(int argc,char**argv){
  if(argc<2){printf("{\"error\":\"usage: media_probe file.mp4\"}\n");return 2;}
  FILE* f=fopen(argv[1],"rb"); if(!f){printf("{\"error\":\"cannot open\"}\n");return 1;}
  fseek(f,0,SEEK_END); long bytes=ftell(f); fseek(f,0,SEEK_SET);
  std::vector<unsigned char> d(bytes); if(fread(d.data(),1,bytes,f)!=(size_t)bytes){fclose(f);return 1;} fclose(f);
  double duration=0; int width=0,height=0; bool ftyp=false;
  for(size_t i=0;i+8<d.size();i++){
    if(!memcmp(&d[i],"ftyp",4)) ftyp=true;
    if(!memcmp(&d[i],"mvhd",4)&&i+32<d.size()){
      int ver=d[i+4];
      if(ver==1){uint32_t ts=be32(&d[i+24]); uint64_t dur=be64(&d[i+28]); if(ts)duration=double(dur)/ts;}
      else{uint32_t ts=be32(&d[i+16]); uint32_t dur=be32(&d[i+20]); if(ts)duration=double(dur)/ts;}
    }
    if(!memcmp(&d[i],"tkhd",4)&&i+8<d.size()){
      // width/height are last 8 bytes of tkhd box (16.16 fixed point)
      uint32_t box=be32(&d[i-4]);
      if(box>=8&&i-4+box<=d.size()&&box>16){
        int w=int(be32(&d[i-4+box-8])>>16), h=int(be32(&d[i-4+box-4])>>16);
        if(w>width){width=w;height=h;}
      }
    }
  }
  printf("{\"ftyp\":%s,\"duration_sec\":%.2f,\"width\":%d,\"height\":%d,\"bytes\":%ld}\n",
         ftyp?"true":"false",duration,width,height,bytes);
  return ftyp?0:1;
}
