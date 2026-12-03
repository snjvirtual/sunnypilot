#include "pose.h"

namespace {
#define DIM 18
#define EDIM 18
#define MEDIM 18
typedef void (*Hfun)(double *, double *, double *);
const static double MAHA_THRESH_4 = 7.814727903251177;
const static double MAHA_THRESH_10 = 7.814727903251177;
const static double MAHA_THRESH_13 = 7.814727903251177;
const static double MAHA_THRESH_14 = 7.814727903251177;

/******************************************************************************
 *                      Code generated with SymPy 1.14.0                      *
 *                                                                            *
 *              See http://www.sympy.org/ for more information.               *
 *                                                                            *
 *                         This file is part of 'ekf'                         *
 ******************************************************************************/
void err_fun(double *nom_x, double *delta_x, double *out_34632260927392238) {
   out_34632260927392238[0] = delta_x[0] + nom_x[0];
   out_34632260927392238[1] = delta_x[1] + nom_x[1];
   out_34632260927392238[2] = delta_x[2] + nom_x[2];
   out_34632260927392238[3] = delta_x[3] + nom_x[3];
   out_34632260927392238[4] = delta_x[4] + nom_x[4];
   out_34632260927392238[5] = delta_x[5] + nom_x[5];
   out_34632260927392238[6] = delta_x[6] + nom_x[6];
   out_34632260927392238[7] = delta_x[7] + nom_x[7];
   out_34632260927392238[8] = delta_x[8] + nom_x[8];
   out_34632260927392238[9] = delta_x[9] + nom_x[9];
   out_34632260927392238[10] = delta_x[10] + nom_x[10];
   out_34632260927392238[11] = delta_x[11] + nom_x[11];
   out_34632260927392238[12] = delta_x[12] + nom_x[12];
   out_34632260927392238[13] = delta_x[13] + nom_x[13];
   out_34632260927392238[14] = delta_x[14] + nom_x[14];
   out_34632260927392238[15] = delta_x[15] + nom_x[15];
   out_34632260927392238[16] = delta_x[16] + nom_x[16];
   out_34632260927392238[17] = delta_x[17] + nom_x[17];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_3570904010174090475) {
   out_3570904010174090475[0] = -nom_x[0] + true_x[0];
   out_3570904010174090475[1] = -nom_x[1] + true_x[1];
   out_3570904010174090475[2] = -nom_x[2] + true_x[2];
   out_3570904010174090475[3] = -nom_x[3] + true_x[3];
   out_3570904010174090475[4] = -nom_x[4] + true_x[4];
   out_3570904010174090475[5] = -nom_x[5] + true_x[5];
   out_3570904010174090475[6] = -nom_x[6] + true_x[6];
   out_3570904010174090475[7] = -nom_x[7] + true_x[7];
   out_3570904010174090475[8] = -nom_x[8] + true_x[8];
   out_3570904010174090475[9] = -nom_x[9] + true_x[9];
   out_3570904010174090475[10] = -nom_x[10] + true_x[10];
   out_3570904010174090475[11] = -nom_x[11] + true_x[11];
   out_3570904010174090475[12] = -nom_x[12] + true_x[12];
   out_3570904010174090475[13] = -nom_x[13] + true_x[13];
   out_3570904010174090475[14] = -nom_x[14] + true_x[14];
   out_3570904010174090475[15] = -nom_x[15] + true_x[15];
   out_3570904010174090475[16] = -nom_x[16] + true_x[16];
   out_3570904010174090475[17] = -nom_x[17] + true_x[17];
}
void H_mod_fun(double *state, double *out_985563114334966941) {
   out_985563114334966941[0] = 1.0;
   out_985563114334966941[1] = 0.0;
   out_985563114334966941[2] = 0.0;
   out_985563114334966941[3] = 0.0;
   out_985563114334966941[4] = 0.0;
   out_985563114334966941[5] = 0.0;
   out_985563114334966941[6] = 0.0;
   out_985563114334966941[7] = 0.0;
   out_985563114334966941[8] = 0.0;
   out_985563114334966941[9] = 0.0;
   out_985563114334966941[10] = 0.0;
   out_985563114334966941[11] = 0.0;
   out_985563114334966941[12] = 0.0;
   out_985563114334966941[13] = 0.0;
   out_985563114334966941[14] = 0.0;
   out_985563114334966941[15] = 0.0;
   out_985563114334966941[16] = 0.0;
   out_985563114334966941[17] = 0.0;
   out_985563114334966941[18] = 0.0;
   out_985563114334966941[19] = 1.0;
   out_985563114334966941[20] = 0.0;
   out_985563114334966941[21] = 0.0;
   out_985563114334966941[22] = 0.0;
   out_985563114334966941[23] = 0.0;
   out_985563114334966941[24] = 0.0;
   out_985563114334966941[25] = 0.0;
   out_985563114334966941[26] = 0.0;
   out_985563114334966941[27] = 0.0;
   out_985563114334966941[28] = 0.0;
   out_985563114334966941[29] = 0.0;
   out_985563114334966941[30] = 0.0;
   out_985563114334966941[31] = 0.0;
   out_985563114334966941[32] = 0.0;
   out_985563114334966941[33] = 0.0;
   out_985563114334966941[34] = 0.0;
   out_985563114334966941[35] = 0.0;
   out_985563114334966941[36] = 0.0;
   out_985563114334966941[37] = 0.0;
   out_985563114334966941[38] = 1.0;
   out_985563114334966941[39] = 0.0;
   out_985563114334966941[40] = 0.0;
   out_985563114334966941[41] = 0.0;
   out_985563114334966941[42] = 0.0;
   out_985563114334966941[43] = 0.0;
   out_985563114334966941[44] = 0.0;
   out_985563114334966941[45] = 0.0;
   out_985563114334966941[46] = 0.0;
   out_985563114334966941[47] = 0.0;
   out_985563114334966941[48] = 0.0;
   out_985563114334966941[49] = 0.0;
   out_985563114334966941[50] = 0.0;
   out_985563114334966941[51] = 0.0;
   out_985563114334966941[52] = 0.0;
   out_985563114334966941[53] = 0.0;
   out_985563114334966941[54] = 0.0;
   out_985563114334966941[55] = 0.0;
   out_985563114334966941[56] = 0.0;
   out_985563114334966941[57] = 1.0;
   out_985563114334966941[58] = 0.0;
   out_985563114334966941[59] = 0.0;
   out_985563114334966941[60] = 0.0;
   out_985563114334966941[61] = 0.0;
   out_985563114334966941[62] = 0.0;
   out_985563114334966941[63] = 0.0;
   out_985563114334966941[64] = 0.0;
   out_985563114334966941[65] = 0.0;
   out_985563114334966941[66] = 0.0;
   out_985563114334966941[67] = 0.0;
   out_985563114334966941[68] = 0.0;
   out_985563114334966941[69] = 0.0;
   out_985563114334966941[70] = 0.0;
   out_985563114334966941[71] = 0.0;
   out_985563114334966941[72] = 0.0;
   out_985563114334966941[73] = 0.0;
   out_985563114334966941[74] = 0.0;
   out_985563114334966941[75] = 0.0;
   out_985563114334966941[76] = 1.0;
   out_985563114334966941[77] = 0.0;
   out_985563114334966941[78] = 0.0;
   out_985563114334966941[79] = 0.0;
   out_985563114334966941[80] = 0.0;
   out_985563114334966941[81] = 0.0;
   out_985563114334966941[82] = 0.0;
   out_985563114334966941[83] = 0.0;
   out_985563114334966941[84] = 0.0;
   out_985563114334966941[85] = 0.0;
   out_985563114334966941[86] = 0.0;
   out_985563114334966941[87] = 0.0;
   out_985563114334966941[88] = 0.0;
   out_985563114334966941[89] = 0.0;
   out_985563114334966941[90] = 0.0;
   out_985563114334966941[91] = 0.0;
   out_985563114334966941[92] = 0.0;
   out_985563114334966941[93] = 0.0;
   out_985563114334966941[94] = 0.0;
   out_985563114334966941[95] = 1.0;
   out_985563114334966941[96] = 0.0;
   out_985563114334966941[97] = 0.0;
   out_985563114334966941[98] = 0.0;
   out_985563114334966941[99] = 0.0;
   out_985563114334966941[100] = 0.0;
   out_985563114334966941[101] = 0.0;
   out_985563114334966941[102] = 0.0;
   out_985563114334966941[103] = 0.0;
   out_985563114334966941[104] = 0.0;
   out_985563114334966941[105] = 0.0;
   out_985563114334966941[106] = 0.0;
   out_985563114334966941[107] = 0.0;
   out_985563114334966941[108] = 0.0;
   out_985563114334966941[109] = 0.0;
   out_985563114334966941[110] = 0.0;
   out_985563114334966941[111] = 0.0;
   out_985563114334966941[112] = 0.0;
   out_985563114334966941[113] = 0.0;
   out_985563114334966941[114] = 1.0;
   out_985563114334966941[115] = 0.0;
   out_985563114334966941[116] = 0.0;
   out_985563114334966941[117] = 0.0;
   out_985563114334966941[118] = 0.0;
   out_985563114334966941[119] = 0.0;
   out_985563114334966941[120] = 0.0;
   out_985563114334966941[121] = 0.0;
   out_985563114334966941[122] = 0.0;
   out_985563114334966941[123] = 0.0;
   out_985563114334966941[124] = 0.0;
   out_985563114334966941[125] = 0.0;
   out_985563114334966941[126] = 0.0;
   out_985563114334966941[127] = 0.0;
   out_985563114334966941[128] = 0.0;
   out_985563114334966941[129] = 0.0;
   out_985563114334966941[130] = 0.0;
   out_985563114334966941[131] = 0.0;
   out_985563114334966941[132] = 0.0;
   out_985563114334966941[133] = 1.0;
   out_985563114334966941[134] = 0.0;
   out_985563114334966941[135] = 0.0;
   out_985563114334966941[136] = 0.0;
   out_985563114334966941[137] = 0.0;
   out_985563114334966941[138] = 0.0;
   out_985563114334966941[139] = 0.0;
   out_985563114334966941[140] = 0.0;
   out_985563114334966941[141] = 0.0;
   out_985563114334966941[142] = 0.0;
   out_985563114334966941[143] = 0.0;
   out_985563114334966941[144] = 0.0;
   out_985563114334966941[145] = 0.0;
   out_985563114334966941[146] = 0.0;
   out_985563114334966941[147] = 0.0;
   out_985563114334966941[148] = 0.0;
   out_985563114334966941[149] = 0.0;
   out_985563114334966941[150] = 0.0;
   out_985563114334966941[151] = 0.0;
   out_985563114334966941[152] = 1.0;
   out_985563114334966941[153] = 0.0;
   out_985563114334966941[154] = 0.0;
   out_985563114334966941[155] = 0.0;
   out_985563114334966941[156] = 0.0;
   out_985563114334966941[157] = 0.0;
   out_985563114334966941[158] = 0.0;
   out_985563114334966941[159] = 0.0;
   out_985563114334966941[160] = 0.0;
   out_985563114334966941[161] = 0.0;
   out_985563114334966941[162] = 0.0;
   out_985563114334966941[163] = 0.0;
   out_985563114334966941[164] = 0.0;
   out_985563114334966941[165] = 0.0;
   out_985563114334966941[166] = 0.0;
   out_985563114334966941[167] = 0.0;
   out_985563114334966941[168] = 0.0;
   out_985563114334966941[169] = 0.0;
   out_985563114334966941[170] = 0.0;
   out_985563114334966941[171] = 1.0;
   out_985563114334966941[172] = 0.0;
   out_985563114334966941[173] = 0.0;
   out_985563114334966941[174] = 0.0;
   out_985563114334966941[175] = 0.0;
   out_985563114334966941[176] = 0.0;
   out_985563114334966941[177] = 0.0;
   out_985563114334966941[178] = 0.0;
   out_985563114334966941[179] = 0.0;
   out_985563114334966941[180] = 0.0;
   out_985563114334966941[181] = 0.0;
   out_985563114334966941[182] = 0.0;
   out_985563114334966941[183] = 0.0;
   out_985563114334966941[184] = 0.0;
   out_985563114334966941[185] = 0.0;
   out_985563114334966941[186] = 0.0;
   out_985563114334966941[187] = 0.0;
   out_985563114334966941[188] = 0.0;
   out_985563114334966941[189] = 0.0;
   out_985563114334966941[190] = 1.0;
   out_985563114334966941[191] = 0.0;
   out_985563114334966941[192] = 0.0;
   out_985563114334966941[193] = 0.0;
   out_985563114334966941[194] = 0.0;
   out_985563114334966941[195] = 0.0;
   out_985563114334966941[196] = 0.0;
   out_985563114334966941[197] = 0.0;
   out_985563114334966941[198] = 0.0;
   out_985563114334966941[199] = 0.0;
   out_985563114334966941[200] = 0.0;
   out_985563114334966941[201] = 0.0;
   out_985563114334966941[202] = 0.0;
   out_985563114334966941[203] = 0.0;
   out_985563114334966941[204] = 0.0;
   out_985563114334966941[205] = 0.0;
   out_985563114334966941[206] = 0.0;
   out_985563114334966941[207] = 0.0;
   out_985563114334966941[208] = 0.0;
   out_985563114334966941[209] = 1.0;
   out_985563114334966941[210] = 0.0;
   out_985563114334966941[211] = 0.0;
   out_985563114334966941[212] = 0.0;
   out_985563114334966941[213] = 0.0;
   out_985563114334966941[214] = 0.0;
   out_985563114334966941[215] = 0.0;
   out_985563114334966941[216] = 0.0;
   out_985563114334966941[217] = 0.0;
   out_985563114334966941[218] = 0.0;
   out_985563114334966941[219] = 0.0;
   out_985563114334966941[220] = 0.0;
   out_985563114334966941[221] = 0.0;
   out_985563114334966941[222] = 0.0;
   out_985563114334966941[223] = 0.0;
   out_985563114334966941[224] = 0.0;
   out_985563114334966941[225] = 0.0;
   out_985563114334966941[226] = 0.0;
   out_985563114334966941[227] = 0.0;
   out_985563114334966941[228] = 1.0;
   out_985563114334966941[229] = 0.0;
   out_985563114334966941[230] = 0.0;
   out_985563114334966941[231] = 0.0;
   out_985563114334966941[232] = 0.0;
   out_985563114334966941[233] = 0.0;
   out_985563114334966941[234] = 0.0;
   out_985563114334966941[235] = 0.0;
   out_985563114334966941[236] = 0.0;
   out_985563114334966941[237] = 0.0;
   out_985563114334966941[238] = 0.0;
   out_985563114334966941[239] = 0.0;
   out_985563114334966941[240] = 0.0;
   out_985563114334966941[241] = 0.0;
   out_985563114334966941[242] = 0.0;
   out_985563114334966941[243] = 0.0;
   out_985563114334966941[244] = 0.0;
   out_985563114334966941[245] = 0.0;
   out_985563114334966941[246] = 0.0;
   out_985563114334966941[247] = 1.0;
   out_985563114334966941[248] = 0.0;
   out_985563114334966941[249] = 0.0;
   out_985563114334966941[250] = 0.0;
   out_985563114334966941[251] = 0.0;
   out_985563114334966941[252] = 0.0;
   out_985563114334966941[253] = 0.0;
   out_985563114334966941[254] = 0.0;
   out_985563114334966941[255] = 0.0;
   out_985563114334966941[256] = 0.0;
   out_985563114334966941[257] = 0.0;
   out_985563114334966941[258] = 0.0;
   out_985563114334966941[259] = 0.0;
   out_985563114334966941[260] = 0.0;
   out_985563114334966941[261] = 0.0;
   out_985563114334966941[262] = 0.0;
   out_985563114334966941[263] = 0.0;
   out_985563114334966941[264] = 0.0;
   out_985563114334966941[265] = 0.0;
   out_985563114334966941[266] = 1.0;
   out_985563114334966941[267] = 0.0;
   out_985563114334966941[268] = 0.0;
   out_985563114334966941[269] = 0.0;
   out_985563114334966941[270] = 0.0;
   out_985563114334966941[271] = 0.0;
   out_985563114334966941[272] = 0.0;
   out_985563114334966941[273] = 0.0;
   out_985563114334966941[274] = 0.0;
   out_985563114334966941[275] = 0.0;
   out_985563114334966941[276] = 0.0;
   out_985563114334966941[277] = 0.0;
   out_985563114334966941[278] = 0.0;
   out_985563114334966941[279] = 0.0;
   out_985563114334966941[280] = 0.0;
   out_985563114334966941[281] = 0.0;
   out_985563114334966941[282] = 0.0;
   out_985563114334966941[283] = 0.0;
   out_985563114334966941[284] = 0.0;
   out_985563114334966941[285] = 1.0;
   out_985563114334966941[286] = 0.0;
   out_985563114334966941[287] = 0.0;
   out_985563114334966941[288] = 0.0;
   out_985563114334966941[289] = 0.0;
   out_985563114334966941[290] = 0.0;
   out_985563114334966941[291] = 0.0;
   out_985563114334966941[292] = 0.0;
   out_985563114334966941[293] = 0.0;
   out_985563114334966941[294] = 0.0;
   out_985563114334966941[295] = 0.0;
   out_985563114334966941[296] = 0.0;
   out_985563114334966941[297] = 0.0;
   out_985563114334966941[298] = 0.0;
   out_985563114334966941[299] = 0.0;
   out_985563114334966941[300] = 0.0;
   out_985563114334966941[301] = 0.0;
   out_985563114334966941[302] = 0.0;
   out_985563114334966941[303] = 0.0;
   out_985563114334966941[304] = 1.0;
   out_985563114334966941[305] = 0.0;
   out_985563114334966941[306] = 0.0;
   out_985563114334966941[307] = 0.0;
   out_985563114334966941[308] = 0.0;
   out_985563114334966941[309] = 0.0;
   out_985563114334966941[310] = 0.0;
   out_985563114334966941[311] = 0.0;
   out_985563114334966941[312] = 0.0;
   out_985563114334966941[313] = 0.0;
   out_985563114334966941[314] = 0.0;
   out_985563114334966941[315] = 0.0;
   out_985563114334966941[316] = 0.0;
   out_985563114334966941[317] = 0.0;
   out_985563114334966941[318] = 0.0;
   out_985563114334966941[319] = 0.0;
   out_985563114334966941[320] = 0.0;
   out_985563114334966941[321] = 0.0;
   out_985563114334966941[322] = 0.0;
   out_985563114334966941[323] = 1.0;
}
void f_fun(double *state, double dt, double *out_9124001860830107940) {
   out_9124001860830107940[0] = atan2((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), -(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]));
   out_9124001860830107940[1] = asin(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]));
   out_9124001860830107940[2] = atan2(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), -(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]));
   out_9124001860830107940[3] = dt*state[12] + state[3];
   out_9124001860830107940[4] = dt*state[13] + state[4];
   out_9124001860830107940[5] = dt*state[14] + state[5];
   out_9124001860830107940[6] = state[6];
   out_9124001860830107940[7] = state[7];
   out_9124001860830107940[8] = state[8];
   out_9124001860830107940[9] = state[9];
   out_9124001860830107940[10] = state[10];
   out_9124001860830107940[11] = state[11];
   out_9124001860830107940[12] = state[12];
   out_9124001860830107940[13] = state[13];
   out_9124001860830107940[14] = state[14];
   out_9124001860830107940[15] = state[15];
   out_9124001860830107940[16] = state[16];
   out_9124001860830107940[17] = state[17];
}
void F_fun(double *state, double dt, double *out_6891054009148457470) {
   out_6891054009148457470[0] = ((-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*cos(state[0])*cos(state[1]) - sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*cos(state[0])*cos(state[1]) - sin(dt*state[6])*sin(state[0])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_6891054009148457470[1] = ((-sin(dt*state[6])*sin(dt*state[8]) - sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*cos(state[1]) - (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*sin(state[1]) - sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(state[0]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*sin(state[1]) + (-sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) + sin(dt*state[8])*cos(dt*state[6]))*cos(state[1]) - sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(state[0]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_6891054009148457470[2] = 0;
   out_6891054009148457470[3] = 0;
   out_6891054009148457470[4] = 0;
   out_6891054009148457470[5] = 0;
   out_6891054009148457470[6] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(dt*cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) - dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_6891054009148457470[7] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*sin(dt*state[7])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[6])*sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) - dt*sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[7])*cos(dt*state[6])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[8])*sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]) - dt*sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_6891054009148457470[8] = ((dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((dt*sin(dt*state[6])*sin(dt*state[8]) + dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_6891054009148457470[9] = 0;
   out_6891054009148457470[10] = 0;
   out_6891054009148457470[11] = 0;
   out_6891054009148457470[12] = 0;
   out_6891054009148457470[13] = 0;
   out_6891054009148457470[14] = 0;
   out_6891054009148457470[15] = 0;
   out_6891054009148457470[16] = 0;
   out_6891054009148457470[17] = 0;
   out_6891054009148457470[18] = (-sin(dt*state[7])*sin(state[0])*cos(state[1]) - sin(dt*state[8])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_6891054009148457470[19] = (-sin(dt*state[7])*sin(state[1])*cos(state[0]) + sin(dt*state[8])*sin(state[0])*sin(state[1])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_6891054009148457470[20] = 0;
   out_6891054009148457470[21] = 0;
   out_6891054009148457470[22] = 0;
   out_6891054009148457470[23] = 0;
   out_6891054009148457470[24] = 0;
   out_6891054009148457470[25] = (dt*sin(dt*state[7])*sin(dt*state[8])*sin(state[0])*cos(state[1]) - dt*sin(dt*state[7])*sin(state[1])*cos(dt*state[8]) + dt*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_6891054009148457470[26] = (-dt*sin(dt*state[8])*sin(state[1])*cos(dt*state[7]) - dt*sin(state[0])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_6891054009148457470[27] = 0;
   out_6891054009148457470[28] = 0;
   out_6891054009148457470[29] = 0;
   out_6891054009148457470[30] = 0;
   out_6891054009148457470[31] = 0;
   out_6891054009148457470[32] = 0;
   out_6891054009148457470[33] = 0;
   out_6891054009148457470[34] = 0;
   out_6891054009148457470[35] = 0;
   out_6891054009148457470[36] = ((sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_6891054009148457470[37] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-sin(dt*state[7])*sin(state[2])*cos(state[0])*cos(state[1]) + sin(dt*state[8])*sin(state[0])*sin(state[2])*cos(dt*state[7])*cos(state[1]) - sin(state[1])*sin(state[2])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(-sin(dt*state[7])*cos(state[0])*cos(state[1])*cos(state[2]) + sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1])*cos(state[2]) - sin(state[1])*cos(dt*state[7])*cos(dt*state[8])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_6891054009148457470[38] = ((-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (-sin(state[0])*sin(state[1])*sin(state[2]) - cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_6891054009148457470[39] = 0;
   out_6891054009148457470[40] = 0;
   out_6891054009148457470[41] = 0;
   out_6891054009148457470[42] = 0;
   out_6891054009148457470[43] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(dt*(sin(state[0])*cos(state[2]) - sin(state[1])*sin(state[2])*cos(state[0]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*sin(state[2])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(dt*(-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_6891054009148457470[44] = (dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*sin(state[2])*cos(dt*state[7])*cos(state[1]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + (dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[7])*cos(state[1])*cos(state[2]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_6891054009148457470[45] = 0;
   out_6891054009148457470[46] = 0;
   out_6891054009148457470[47] = 0;
   out_6891054009148457470[48] = 0;
   out_6891054009148457470[49] = 0;
   out_6891054009148457470[50] = 0;
   out_6891054009148457470[51] = 0;
   out_6891054009148457470[52] = 0;
   out_6891054009148457470[53] = 0;
   out_6891054009148457470[54] = 0;
   out_6891054009148457470[55] = 0;
   out_6891054009148457470[56] = 0;
   out_6891054009148457470[57] = 1;
   out_6891054009148457470[58] = 0;
   out_6891054009148457470[59] = 0;
   out_6891054009148457470[60] = 0;
   out_6891054009148457470[61] = 0;
   out_6891054009148457470[62] = 0;
   out_6891054009148457470[63] = 0;
   out_6891054009148457470[64] = 0;
   out_6891054009148457470[65] = 0;
   out_6891054009148457470[66] = dt;
   out_6891054009148457470[67] = 0;
   out_6891054009148457470[68] = 0;
   out_6891054009148457470[69] = 0;
   out_6891054009148457470[70] = 0;
   out_6891054009148457470[71] = 0;
   out_6891054009148457470[72] = 0;
   out_6891054009148457470[73] = 0;
   out_6891054009148457470[74] = 0;
   out_6891054009148457470[75] = 0;
   out_6891054009148457470[76] = 1;
   out_6891054009148457470[77] = 0;
   out_6891054009148457470[78] = 0;
   out_6891054009148457470[79] = 0;
   out_6891054009148457470[80] = 0;
   out_6891054009148457470[81] = 0;
   out_6891054009148457470[82] = 0;
   out_6891054009148457470[83] = 0;
   out_6891054009148457470[84] = 0;
   out_6891054009148457470[85] = dt;
   out_6891054009148457470[86] = 0;
   out_6891054009148457470[87] = 0;
   out_6891054009148457470[88] = 0;
   out_6891054009148457470[89] = 0;
   out_6891054009148457470[90] = 0;
   out_6891054009148457470[91] = 0;
   out_6891054009148457470[92] = 0;
   out_6891054009148457470[93] = 0;
   out_6891054009148457470[94] = 0;
   out_6891054009148457470[95] = 1;
   out_6891054009148457470[96] = 0;
   out_6891054009148457470[97] = 0;
   out_6891054009148457470[98] = 0;
   out_6891054009148457470[99] = 0;
   out_6891054009148457470[100] = 0;
   out_6891054009148457470[101] = 0;
   out_6891054009148457470[102] = 0;
   out_6891054009148457470[103] = 0;
   out_6891054009148457470[104] = dt;
   out_6891054009148457470[105] = 0;
   out_6891054009148457470[106] = 0;
   out_6891054009148457470[107] = 0;
   out_6891054009148457470[108] = 0;
   out_6891054009148457470[109] = 0;
   out_6891054009148457470[110] = 0;
   out_6891054009148457470[111] = 0;
   out_6891054009148457470[112] = 0;
   out_6891054009148457470[113] = 0;
   out_6891054009148457470[114] = 1;
   out_6891054009148457470[115] = 0;
   out_6891054009148457470[116] = 0;
   out_6891054009148457470[117] = 0;
   out_6891054009148457470[118] = 0;
   out_6891054009148457470[119] = 0;
   out_6891054009148457470[120] = 0;
   out_6891054009148457470[121] = 0;
   out_6891054009148457470[122] = 0;
   out_6891054009148457470[123] = 0;
   out_6891054009148457470[124] = 0;
   out_6891054009148457470[125] = 0;
   out_6891054009148457470[126] = 0;
   out_6891054009148457470[127] = 0;
   out_6891054009148457470[128] = 0;
   out_6891054009148457470[129] = 0;
   out_6891054009148457470[130] = 0;
   out_6891054009148457470[131] = 0;
   out_6891054009148457470[132] = 0;
   out_6891054009148457470[133] = 1;
   out_6891054009148457470[134] = 0;
   out_6891054009148457470[135] = 0;
   out_6891054009148457470[136] = 0;
   out_6891054009148457470[137] = 0;
   out_6891054009148457470[138] = 0;
   out_6891054009148457470[139] = 0;
   out_6891054009148457470[140] = 0;
   out_6891054009148457470[141] = 0;
   out_6891054009148457470[142] = 0;
   out_6891054009148457470[143] = 0;
   out_6891054009148457470[144] = 0;
   out_6891054009148457470[145] = 0;
   out_6891054009148457470[146] = 0;
   out_6891054009148457470[147] = 0;
   out_6891054009148457470[148] = 0;
   out_6891054009148457470[149] = 0;
   out_6891054009148457470[150] = 0;
   out_6891054009148457470[151] = 0;
   out_6891054009148457470[152] = 1;
   out_6891054009148457470[153] = 0;
   out_6891054009148457470[154] = 0;
   out_6891054009148457470[155] = 0;
   out_6891054009148457470[156] = 0;
   out_6891054009148457470[157] = 0;
   out_6891054009148457470[158] = 0;
   out_6891054009148457470[159] = 0;
   out_6891054009148457470[160] = 0;
   out_6891054009148457470[161] = 0;
   out_6891054009148457470[162] = 0;
   out_6891054009148457470[163] = 0;
   out_6891054009148457470[164] = 0;
   out_6891054009148457470[165] = 0;
   out_6891054009148457470[166] = 0;
   out_6891054009148457470[167] = 0;
   out_6891054009148457470[168] = 0;
   out_6891054009148457470[169] = 0;
   out_6891054009148457470[170] = 0;
   out_6891054009148457470[171] = 1;
   out_6891054009148457470[172] = 0;
   out_6891054009148457470[173] = 0;
   out_6891054009148457470[174] = 0;
   out_6891054009148457470[175] = 0;
   out_6891054009148457470[176] = 0;
   out_6891054009148457470[177] = 0;
   out_6891054009148457470[178] = 0;
   out_6891054009148457470[179] = 0;
   out_6891054009148457470[180] = 0;
   out_6891054009148457470[181] = 0;
   out_6891054009148457470[182] = 0;
   out_6891054009148457470[183] = 0;
   out_6891054009148457470[184] = 0;
   out_6891054009148457470[185] = 0;
   out_6891054009148457470[186] = 0;
   out_6891054009148457470[187] = 0;
   out_6891054009148457470[188] = 0;
   out_6891054009148457470[189] = 0;
   out_6891054009148457470[190] = 1;
   out_6891054009148457470[191] = 0;
   out_6891054009148457470[192] = 0;
   out_6891054009148457470[193] = 0;
   out_6891054009148457470[194] = 0;
   out_6891054009148457470[195] = 0;
   out_6891054009148457470[196] = 0;
   out_6891054009148457470[197] = 0;
   out_6891054009148457470[198] = 0;
   out_6891054009148457470[199] = 0;
   out_6891054009148457470[200] = 0;
   out_6891054009148457470[201] = 0;
   out_6891054009148457470[202] = 0;
   out_6891054009148457470[203] = 0;
   out_6891054009148457470[204] = 0;
   out_6891054009148457470[205] = 0;
   out_6891054009148457470[206] = 0;
   out_6891054009148457470[207] = 0;
   out_6891054009148457470[208] = 0;
   out_6891054009148457470[209] = 1;
   out_6891054009148457470[210] = 0;
   out_6891054009148457470[211] = 0;
   out_6891054009148457470[212] = 0;
   out_6891054009148457470[213] = 0;
   out_6891054009148457470[214] = 0;
   out_6891054009148457470[215] = 0;
   out_6891054009148457470[216] = 0;
   out_6891054009148457470[217] = 0;
   out_6891054009148457470[218] = 0;
   out_6891054009148457470[219] = 0;
   out_6891054009148457470[220] = 0;
   out_6891054009148457470[221] = 0;
   out_6891054009148457470[222] = 0;
   out_6891054009148457470[223] = 0;
   out_6891054009148457470[224] = 0;
   out_6891054009148457470[225] = 0;
   out_6891054009148457470[226] = 0;
   out_6891054009148457470[227] = 0;
   out_6891054009148457470[228] = 1;
   out_6891054009148457470[229] = 0;
   out_6891054009148457470[230] = 0;
   out_6891054009148457470[231] = 0;
   out_6891054009148457470[232] = 0;
   out_6891054009148457470[233] = 0;
   out_6891054009148457470[234] = 0;
   out_6891054009148457470[235] = 0;
   out_6891054009148457470[236] = 0;
   out_6891054009148457470[237] = 0;
   out_6891054009148457470[238] = 0;
   out_6891054009148457470[239] = 0;
   out_6891054009148457470[240] = 0;
   out_6891054009148457470[241] = 0;
   out_6891054009148457470[242] = 0;
   out_6891054009148457470[243] = 0;
   out_6891054009148457470[244] = 0;
   out_6891054009148457470[245] = 0;
   out_6891054009148457470[246] = 0;
   out_6891054009148457470[247] = 1;
   out_6891054009148457470[248] = 0;
   out_6891054009148457470[249] = 0;
   out_6891054009148457470[250] = 0;
   out_6891054009148457470[251] = 0;
   out_6891054009148457470[252] = 0;
   out_6891054009148457470[253] = 0;
   out_6891054009148457470[254] = 0;
   out_6891054009148457470[255] = 0;
   out_6891054009148457470[256] = 0;
   out_6891054009148457470[257] = 0;
   out_6891054009148457470[258] = 0;
   out_6891054009148457470[259] = 0;
   out_6891054009148457470[260] = 0;
   out_6891054009148457470[261] = 0;
   out_6891054009148457470[262] = 0;
   out_6891054009148457470[263] = 0;
   out_6891054009148457470[264] = 0;
   out_6891054009148457470[265] = 0;
   out_6891054009148457470[266] = 1;
   out_6891054009148457470[267] = 0;
   out_6891054009148457470[268] = 0;
   out_6891054009148457470[269] = 0;
   out_6891054009148457470[270] = 0;
   out_6891054009148457470[271] = 0;
   out_6891054009148457470[272] = 0;
   out_6891054009148457470[273] = 0;
   out_6891054009148457470[274] = 0;
   out_6891054009148457470[275] = 0;
   out_6891054009148457470[276] = 0;
   out_6891054009148457470[277] = 0;
   out_6891054009148457470[278] = 0;
   out_6891054009148457470[279] = 0;
   out_6891054009148457470[280] = 0;
   out_6891054009148457470[281] = 0;
   out_6891054009148457470[282] = 0;
   out_6891054009148457470[283] = 0;
   out_6891054009148457470[284] = 0;
   out_6891054009148457470[285] = 1;
   out_6891054009148457470[286] = 0;
   out_6891054009148457470[287] = 0;
   out_6891054009148457470[288] = 0;
   out_6891054009148457470[289] = 0;
   out_6891054009148457470[290] = 0;
   out_6891054009148457470[291] = 0;
   out_6891054009148457470[292] = 0;
   out_6891054009148457470[293] = 0;
   out_6891054009148457470[294] = 0;
   out_6891054009148457470[295] = 0;
   out_6891054009148457470[296] = 0;
   out_6891054009148457470[297] = 0;
   out_6891054009148457470[298] = 0;
   out_6891054009148457470[299] = 0;
   out_6891054009148457470[300] = 0;
   out_6891054009148457470[301] = 0;
   out_6891054009148457470[302] = 0;
   out_6891054009148457470[303] = 0;
   out_6891054009148457470[304] = 1;
   out_6891054009148457470[305] = 0;
   out_6891054009148457470[306] = 0;
   out_6891054009148457470[307] = 0;
   out_6891054009148457470[308] = 0;
   out_6891054009148457470[309] = 0;
   out_6891054009148457470[310] = 0;
   out_6891054009148457470[311] = 0;
   out_6891054009148457470[312] = 0;
   out_6891054009148457470[313] = 0;
   out_6891054009148457470[314] = 0;
   out_6891054009148457470[315] = 0;
   out_6891054009148457470[316] = 0;
   out_6891054009148457470[317] = 0;
   out_6891054009148457470[318] = 0;
   out_6891054009148457470[319] = 0;
   out_6891054009148457470[320] = 0;
   out_6891054009148457470[321] = 0;
   out_6891054009148457470[322] = 0;
   out_6891054009148457470[323] = 1;
}
void h_4(double *state, double *unused, double *out_536478882850029819) {
   out_536478882850029819[0] = state[6] + state[9];
   out_536478882850029819[1] = state[7] + state[10];
   out_536478882850029819[2] = state[8] + state[11];
}
void H_4(double *state, double *unused, double *out_1739724116389679548) {
   out_1739724116389679548[0] = 0;
   out_1739724116389679548[1] = 0;
   out_1739724116389679548[2] = 0;
   out_1739724116389679548[3] = 0;
   out_1739724116389679548[4] = 0;
   out_1739724116389679548[5] = 0;
   out_1739724116389679548[6] = 1;
   out_1739724116389679548[7] = 0;
   out_1739724116389679548[8] = 0;
   out_1739724116389679548[9] = 1;
   out_1739724116389679548[10] = 0;
   out_1739724116389679548[11] = 0;
   out_1739724116389679548[12] = 0;
   out_1739724116389679548[13] = 0;
   out_1739724116389679548[14] = 0;
   out_1739724116389679548[15] = 0;
   out_1739724116389679548[16] = 0;
   out_1739724116389679548[17] = 0;
   out_1739724116389679548[18] = 0;
   out_1739724116389679548[19] = 0;
   out_1739724116389679548[20] = 0;
   out_1739724116389679548[21] = 0;
   out_1739724116389679548[22] = 0;
   out_1739724116389679548[23] = 0;
   out_1739724116389679548[24] = 0;
   out_1739724116389679548[25] = 1;
   out_1739724116389679548[26] = 0;
   out_1739724116389679548[27] = 0;
   out_1739724116389679548[28] = 1;
   out_1739724116389679548[29] = 0;
   out_1739724116389679548[30] = 0;
   out_1739724116389679548[31] = 0;
   out_1739724116389679548[32] = 0;
   out_1739724116389679548[33] = 0;
   out_1739724116389679548[34] = 0;
   out_1739724116389679548[35] = 0;
   out_1739724116389679548[36] = 0;
   out_1739724116389679548[37] = 0;
   out_1739724116389679548[38] = 0;
   out_1739724116389679548[39] = 0;
   out_1739724116389679548[40] = 0;
   out_1739724116389679548[41] = 0;
   out_1739724116389679548[42] = 0;
   out_1739724116389679548[43] = 0;
   out_1739724116389679548[44] = 1;
   out_1739724116389679548[45] = 0;
   out_1739724116389679548[46] = 0;
   out_1739724116389679548[47] = 1;
   out_1739724116389679548[48] = 0;
   out_1739724116389679548[49] = 0;
   out_1739724116389679548[50] = 0;
   out_1739724116389679548[51] = 0;
   out_1739724116389679548[52] = 0;
   out_1739724116389679548[53] = 0;
}
void h_10(double *state, double *unused, double *out_547798168329241660) {
   out_547798168329241660[0] = 9.8100000000000005*sin(state[1]) - state[4]*state[8] + state[5]*state[7] + state[12] + state[15];
   out_547798168329241660[1] = -9.8100000000000005*sin(state[0])*cos(state[1]) + state[3]*state[8] - state[5]*state[6] + state[13] + state[16];
   out_547798168329241660[2] = -9.8100000000000005*cos(state[0])*cos(state[1]) - state[3]*state[7] + state[4]*state[6] + state[14] + state[17];
}
void H_10(double *state, double *unused, double *out_5023530541996552894) {
   out_5023530541996552894[0] = 0;
   out_5023530541996552894[1] = 9.8100000000000005*cos(state[1]);
   out_5023530541996552894[2] = 0;
   out_5023530541996552894[3] = 0;
   out_5023530541996552894[4] = -state[8];
   out_5023530541996552894[5] = state[7];
   out_5023530541996552894[6] = 0;
   out_5023530541996552894[7] = state[5];
   out_5023530541996552894[8] = -state[4];
   out_5023530541996552894[9] = 0;
   out_5023530541996552894[10] = 0;
   out_5023530541996552894[11] = 0;
   out_5023530541996552894[12] = 1;
   out_5023530541996552894[13] = 0;
   out_5023530541996552894[14] = 0;
   out_5023530541996552894[15] = 1;
   out_5023530541996552894[16] = 0;
   out_5023530541996552894[17] = 0;
   out_5023530541996552894[18] = -9.8100000000000005*cos(state[0])*cos(state[1]);
   out_5023530541996552894[19] = 9.8100000000000005*sin(state[0])*sin(state[1]);
   out_5023530541996552894[20] = 0;
   out_5023530541996552894[21] = state[8];
   out_5023530541996552894[22] = 0;
   out_5023530541996552894[23] = -state[6];
   out_5023530541996552894[24] = -state[5];
   out_5023530541996552894[25] = 0;
   out_5023530541996552894[26] = state[3];
   out_5023530541996552894[27] = 0;
   out_5023530541996552894[28] = 0;
   out_5023530541996552894[29] = 0;
   out_5023530541996552894[30] = 0;
   out_5023530541996552894[31] = 1;
   out_5023530541996552894[32] = 0;
   out_5023530541996552894[33] = 0;
   out_5023530541996552894[34] = 1;
   out_5023530541996552894[35] = 0;
   out_5023530541996552894[36] = 9.8100000000000005*sin(state[0])*cos(state[1]);
   out_5023530541996552894[37] = 9.8100000000000005*sin(state[1])*cos(state[0]);
   out_5023530541996552894[38] = 0;
   out_5023530541996552894[39] = -state[7];
   out_5023530541996552894[40] = state[6];
   out_5023530541996552894[41] = 0;
   out_5023530541996552894[42] = state[4];
   out_5023530541996552894[43] = -state[3];
   out_5023530541996552894[44] = 0;
   out_5023530541996552894[45] = 0;
   out_5023530541996552894[46] = 0;
   out_5023530541996552894[47] = 0;
   out_5023530541996552894[48] = 0;
   out_5023530541996552894[49] = 0;
   out_5023530541996552894[50] = 1;
   out_5023530541996552894[51] = 0;
   out_5023530541996552894[52] = 0;
   out_5023530541996552894[53] = 1;
}
void h_13(double *state, double *unused, double *out_5808798462108096335) {
   out_5808798462108096335[0] = state[3];
   out_5808798462108096335[1] = state[4];
   out_5808798462108096335[2] = state[5];
}
void H_13(double *state, double *unused, double *out_2094031346912844476) {
   out_2094031346912844476[0] = 0;
   out_2094031346912844476[1] = 0;
   out_2094031346912844476[2] = 0;
   out_2094031346912844476[3] = 1;
   out_2094031346912844476[4] = 0;
   out_2094031346912844476[5] = 0;
   out_2094031346912844476[6] = 0;
   out_2094031346912844476[7] = 0;
   out_2094031346912844476[8] = 0;
   out_2094031346912844476[9] = 0;
   out_2094031346912844476[10] = 0;
   out_2094031346912844476[11] = 0;
   out_2094031346912844476[12] = 0;
   out_2094031346912844476[13] = 0;
   out_2094031346912844476[14] = 0;
   out_2094031346912844476[15] = 0;
   out_2094031346912844476[16] = 0;
   out_2094031346912844476[17] = 0;
   out_2094031346912844476[18] = 0;
   out_2094031346912844476[19] = 0;
   out_2094031346912844476[20] = 0;
   out_2094031346912844476[21] = 0;
   out_2094031346912844476[22] = 1;
   out_2094031346912844476[23] = 0;
   out_2094031346912844476[24] = 0;
   out_2094031346912844476[25] = 0;
   out_2094031346912844476[26] = 0;
   out_2094031346912844476[27] = 0;
   out_2094031346912844476[28] = 0;
   out_2094031346912844476[29] = 0;
   out_2094031346912844476[30] = 0;
   out_2094031346912844476[31] = 0;
   out_2094031346912844476[32] = 0;
   out_2094031346912844476[33] = 0;
   out_2094031346912844476[34] = 0;
   out_2094031346912844476[35] = 0;
   out_2094031346912844476[36] = 0;
   out_2094031346912844476[37] = 0;
   out_2094031346912844476[38] = 0;
   out_2094031346912844476[39] = 0;
   out_2094031346912844476[40] = 0;
   out_2094031346912844476[41] = 1;
   out_2094031346912844476[42] = 0;
   out_2094031346912844476[43] = 0;
   out_2094031346912844476[44] = 0;
   out_2094031346912844476[45] = 0;
   out_2094031346912844476[46] = 0;
   out_2094031346912844476[47] = 0;
   out_2094031346912844476[48] = 0;
   out_2094031346912844476[49] = 0;
   out_2094031346912844476[50] = 0;
   out_2094031346912844476[51] = 0;
   out_2094031346912844476[52] = 0;
   out_2094031346912844476[53] = 0;
}
void h_14(double *state, double *unused, double *out_3884369105404373820) {
   out_3884369105404373820[0] = state[6];
   out_3884369105404373820[1] = state[7];
   out_3884369105404373820[2] = state[8];
}
void H_14(double *state, double *unused, double *out_1343064315905692748) {
   out_1343064315905692748[0] = 0;
   out_1343064315905692748[1] = 0;
   out_1343064315905692748[2] = 0;
   out_1343064315905692748[3] = 0;
   out_1343064315905692748[4] = 0;
   out_1343064315905692748[5] = 0;
   out_1343064315905692748[6] = 1;
   out_1343064315905692748[7] = 0;
   out_1343064315905692748[8] = 0;
   out_1343064315905692748[9] = 0;
   out_1343064315905692748[10] = 0;
   out_1343064315905692748[11] = 0;
   out_1343064315905692748[12] = 0;
   out_1343064315905692748[13] = 0;
   out_1343064315905692748[14] = 0;
   out_1343064315905692748[15] = 0;
   out_1343064315905692748[16] = 0;
   out_1343064315905692748[17] = 0;
   out_1343064315905692748[18] = 0;
   out_1343064315905692748[19] = 0;
   out_1343064315905692748[20] = 0;
   out_1343064315905692748[21] = 0;
   out_1343064315905692748[22] = 0;
   out_1343064315905692748[23] = 0;
   out_1343064315905692748[24] = 0;
   out_1343064315905692748[25] = 1;
   out_1343064315905692748[26] = 0;
   out_1343064315905692748[27] = 0;
   out_1343064315905692748[28] = 0;
   out_1343064315905692748[29] = 0;
   out_1343064315905692748[30] = 0;
   out_1343064315905692748[31] = 0;
   out_1343064315905692748[32] = 0;
   out_1343064315905692748[33] = 0;
   out_1343064315905692748[34] = 0;
   out_1343064315905692748[35] = 0;
   out_1343064315905692748[36] = 0;
   out_1343064315905692748[37] = 0;
   out_1343064315905692748[38] = 0;
   out_1343064315905692748[39] = 0;
   out_1343064315905692748[40] = 0;
   out_1343064315905692748[41] = 0;
   out_1343064315905692748[42] = 0;
   out_1343064315905692748[43] = 0;
   out_1343064315905692748[44] = 1;
   out_1343064315905692748[45] = 0;
   out_1343064315905692748[46] = 0;
   out_1343064315905692748[47] = 0;
   out_1343064315905692748[48] = 0;
   out_1343064315905692748[49] = 0;
   out_1343064315905692748[50] = 0;
   out_1343064315905692748[51] = 0;
   out_1343064315905692748[52] = 0;
   out_1343064315905692748[53] = 0;
}
#include <eigen3/Eigen/Dense>
#include <iostream>

typedef Eigen::Matrix<double, DIM, DIM, Eigen::RowMajor> DDM;
typedef Eigen::Matrix<double, EDIM, EDIM, Eigen::RowMajor> EEM;
typedef Eigen::Matrix<double, DIM, EDIM, Eigen::RowMajor> DEM;

void predict(double *in_x, double *in_P, double *in_Q, double dt) {
  typedef Eigen::Matrix<double, MEDIM, MEDIM, Eigen::RowMajor> RRM;

  double nx[DIM] = {0};
  double in_F[EDIM*EDIM] = {0};

  // functions from sympy
  f_fun(in_x, dt, nx);
  F_fun(in_x, dt, in_F);


  EEM F(in_F);
  EEM P(in_P);
  EEM Q(in_Q);

  RRM F_main = F.topLeftCorner(MEDIM, MEDIM);
  P.topLeftCorner(MEDIM, MEDIM) = (F_main * P.topLeftCorner(MEDIM, MEDIM)) * F_main.transpose();
  P.topRightCorner(MEDIM, EDIM - MEDIM) = F_main * P.topRightCorner(MEDIM, EDIM - MEDIM);
  P.bottomLeftCorner(EDIM - MEDIM, MEDIM) = P.bottomLeftCorner(EDIM - MEDIM, MEDIM) * F_main.transpose();

  P = P + dt*Q;

  // copy out state
  memcpy(in_x, nx, DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
}

// note: extra_args dim only correct when null space projecting
// otherwise 1
template <int ZDIM, int EADIM, bool MAHA_TEST>
void update(double *in_x, double *in_P, Hfun h_fun, Hfun H_fun, Hfun Hea_fun, double *in_z, double *in_R, double *in_ea, double MAHA_THRESHOLD) {
  typedef Eigen::Matrix<double, ZDIM, ZDIM, Eigen::RowMajor> ZZM;
  typedef Eigen::Matrix<double, ZDIM, DIM, Eigen::RowMajor> ZDM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, EDIM, Eigen::RowMajor> XEM;
  //typedef Eigen::Matrix<double, EDIM, ZDIM, Eigen::RowMajor> EZM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, 1> X1M;
  typedef Eigen::Matrix<double, Eigen::Dynamic, Eigen::Dynamic, Eigen::RowMajor> XXM;

  double in_hx[ZDIM] = {0};
  double in_H[ZDIM * DIM] = {0};
  double in_H_mod[EDIM * DIM] = {0};
  double delta_x[EDIM] = {0};
  double x_new[DIM] = {0};


  // state x, P
  Eigen::Matrix<double, ZDIM, 1> z(in_z);
  EEM P(in_P);
  ZZM pre_R(in_R);

  // functions from sympy
  h_fun(in_x, in_ea, in_hx);
  H_fun(in_x, in_ea, in_H);
  ZDM pre_H(in_H);

  // get y (y = z - hx)
  Eigen::Matrix<double, ZDIM, 1> pre_y(in_hx); pre_y = z - pre_y;
  X1M y; XXM H; XXM R;
  if (Hea_fun){
    typedef Eigen::Matrix<double, ZDIM, EADIM, Eigen::RowMajor> ZAM;
    double in_Hea[ZDIM * EADIM] = {0};
    Hea_fun(in_x, in_ea, in_Hea);
    ZAM Hea(in_Hea);
    XXM A = Hea.transpose().fullPivLu().kernel();


    y = A.transpose() * pre_y;
    H = A.transpose() * pre_H;
    R = A.transpose() * pre_R * A;
  } else {
    y = pre_y;
    H = pre_H;
    R = pre_R;
  }
  // get modified H
  H_mod_fun(in_x, in_H_mod);
  DEM H_mod(in_H_mod);
  XEM H_err = H * H_mod;

  // Do mahalobis distance test
  if (MAHA_TEST){
    XXM a = (H_err * P * H_err.transpose() + R).inverse();
    double maha_dist = y.transpose() * a * y;
    if (maha_dist > MAHA_THRESHOLD){
      R = 1.0e16 * R;
    }
  }

  // Outlier resilient weighting
  double weight = 1;//(1.5)/(1 + y.squaredNorm()/R.sum());

  // kalman gains and I_KH
  XXM S = ((H_err * P) * H_err.transpose()) + R/weight;
  XEM KT = S.fullPivLu().solve(H_err * P.transpose());
  //EZM K = KT.transpose(); TODO: WHY DOES THIS NOT COMPILE?
  //EZM K = S.fullPivLu().solve(H_err * P.transpose()).transpose();
  //std::cout << "Here is the matrix rot:\n" << K << std::endl;
  EEM I_KH = Eigen::Matrix<double, EDIM, EDIM>::Identity() - (KT.transpose() * H_err);

  // update state by injecting dx
  Eigen::Matrix<double, EDIM, 1> dx(delta_x);
  dx  = (KT.transpose() * y);
  memcpy(delta_x, dx.data(), EDIM * sizeof(double));
  err_fun(in_x, delta_x, x_new);
  Eigen::Matrix<double, DIM, 1> x(x_new);

  // update cov
  P = ((I_KH * P) * I_KH.transpose()) + ((KT.transpose() * R) * KT);

  // copy out state
  memcpy(in_x, x.data(), DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
  memcpy(in_z, y.data(), y.rows() * sizeof(double));
}




}
extern "C" {

void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_4, H_4, NULL, in_z, in_R, in_ea, MAHA_THRESH_4);
}
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_10, H_10, NULL, in_z, in_R, in_ea, MAHA_THRESH_10);
}
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_13, H_13, NULL, in_z, in_R, in_ea, MAHA_THRESH_13);
}
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_14, H_14, NULL, in_z, in_R, in_ea, MAHA_THRESH_14);
}
void pose_err_fun(double *nom_x, double *delta_x, double *out_34632260927392238) {
  err_fun(nom_x, delta_x, out_34632260927392238);
}
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_3570904010174090475) {
  inv_err_fun(nom_x, true_x, out_3570904010174090475);
}
void pose_H_mod_fun(double *state, double *out_985563114334966941) {
  H_mod_fun(state, out_985563114334966941);
}
void pose_f_fun(double *state, double dt, double *out_9124001860830107940) {
  f_fun(state,  dt, out_9124001860830107940);
}
void pose_F_fun(double *state, double dt, double *out_6891054009148457470) {
  F_fun(state,  dt, out_6891054009148457470);
}
void pose_h_4(double *state, double *unused, double *out_536478882850029819) {
  h_4(state, unused, out_536478882850029819);
}
void pose_H_4(double *state, double *unused, double *out_1739724116389679548) {
  H_4(state, unused, out_1739724116389679548);
}
void pose_h_10(double *state, double *unused, double *out_547798168329241660) {
  h_10(state, unused, out_547798168329241660);
}
void pose_H_10(double *state, double *unused, double *out_5023530541996552894) {
  H_10(state, unused, out_5023530541996552894);
}
void pose_h_13(double *state, double *unused, double *out_5808798462108096335) {
  h_13(state, unused, out_5808798462108096335);
}
void pose_H_13(double *state, double *unused, double *out_2094031346912844476) {
  H_13(state, unused, out_2094031346912844476);
}
void pose_h_14(double *state, double *unused, double *out_3884369105404373820) {
  h_14(state, unused, out_3884369105404373820);
}
void pose_H_14(double *state, double *unused, double *out_1343064315905692748) {
  H_14(state, unused, out_1343064315905692748);
}
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt) {
  predict(in_x, in_P, in_Q, dt);
}
}

const EKF pose = {
  .name = "pose",
  .kinds = { 4, 10, 13, 14 },
  .feature_kinds = {  },
  .f_fun = pose_f_fun,
  .F_fun = pose_F_fun,
  .err_fun = pose_err_fun,
  .inv_err_fun = pose_inv_err_fun,
  .H_mod_fun = pose_H_mod_fun,
  .predict = pose_predict,
  .hs = {
    { 4, pose_h_4 },
    { 10, pose_h_10 },
    { 13, pose_h_13 },
    { 14, pose_h_14 },
  },
  .Hs = {
    { 4, pose_H_4 },
    { 10, pose_H_10 },
    { 13, pose_H_13 },
    { 14, pose_H_14 },
  },
  .updates = {
    { 4, pose_update_4 },
    { 10, pose_update_10 },
    { 13, pose_update_13 },
    { 14, pose_update_14 },
  },
  .Hes = {
  },
  .sets = {
  },
  .extra_routines = {
  },
};

ekf_lib_init(pose)
